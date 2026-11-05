import json
import time
import unittest
from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import redis

from app.services import alerts


class FakeRedis:
    def __init__(self):
        self.data = {}

    def get(self, key):
        return self.data.get(key)

    def set(self, key, value, nx=False, ex=None):
        if nx and key in self.data:
            return None
        self.data[key] = value
        return True

    def delete(self, key):
        return 1 if self.data.pop(key, None) is not None else 0


class WorkerProblemTests(unittest.TestCase):
    def setUp(self):
        self.redis = FakeRedis()
        p = patch.object(alerts, "_redis", return_value=self.redis)
        p.start()
        self.addCleanup(p.stop)

    def test_healthy_after_heartbeat(self):
        alerts.record_heartbeat()
        self.assertIsNone(alerts.worker_problem())

    def test_missing_heartbeat_means_worker_or_beat_down(self):
        self.assertIn("pararam", alerts.worker_problem())

    def test_detects_worker_running_other_code_version(self):
        self.redis.set(alerts.HEARTBEAT_KEY, json.dumps({"ts": int(time.time()), "fingerprint": "antigo"}))
        self.assertIn("versão de código diferente", alerts.worker_problem())

    def test_redis_down_is_reported(self):
        quebrado = MagicMock()
        quebrado.get.side_effect = redis.RedisError("down")
        with patch.object(alerts, "_redis", return_value=quebrado):
            self.assertIn("Redis", alerts.worker_problem())


class WatchdogTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.redis = FakeRedis()
        self.send = AsyncMock(return_value=True)
        for p in (patch.object(alerts, "_redis", return_value=self.redis),
                  patch.object(alerts, "send_alert", self.send)):
            p.start()
            self.addCleanup(p.stop)

    async def test_single_bad_reading_does_not_alert(self):
        # Um deploy recria os containers: uma leitura ruim isolada não vira e-mail.
        falhas = await alerts.check_worker_once(0)
        self.assertEqual(falhas, 1)
        self.send.assert_not_awaited()

    async def test_alerts_once_on_persistent_problem(self):
        falhas = 0
        for _ in range(4):
            falhas = await alerts.check_worker_once(falhas)
        self.assertEqual(falhas, 4)
        self.send.assert_awaited_once()
        self.assertIn("worker", self.send.await_args.args[0])

    async def test_recovery_notice_is_sent_once_and_rearms_alert(self):
        await alerts.check_worker_once(1)
        self.assertEqual(self.send.await_count, 1)

        alerts.record_heartbeat()
        self.assertEqual(await alerts.check_worker_once(2), 0)
        await alerts.check_worker_once(0)
        self.assertEqual(self.send.await_count, 2)
        self.assertIn("voltou", self.send.await_args.args[0])

        self.redis.delete(alerts.HEARTBEAT_KEY)
        await alerts.check_worker_once(1)
        self.assertEqual(self.send.await_count, 3)  # novo problema volta a avisar

    async def test_no_recovery_notice_without_previous_alert(self):
        alerts.record_heartbeat()
        await alerts.check_worker_once(0)
        self.send.assert_not_awaited()


class _Rows:
    def __init__(self, scalars=None, rows=None):
        self._scalars, self._rows = scalars or [], rows or []

    def scalars(self):
        return SimpleNamespace(all=lambda: self._scalars)

    def all(self):
        return self._rows


class PaymentProblemsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.redis = FakeRedis()
        self.send = AsyncMock(return_value=True)
        for p in (patch.object(alerts, "_redis", return_value=self.redis),
                  patch.object(alerts, "send_alert", self.send)):
            p.start()
            self.addCleanup(p.stop)

    def _db(self, bloqueado=Decimal("10.00"), retido=Decimal("10.00")):
        db = AsyncMock()
        db.execute = AsyncMock(side_effect=[
            _Rows(scalars=[SimpleNamespace(acao="PAGAMENTO_DIVERGENTE", entidade_id="pay-1"),
                           SimpleNamespace(acao="PAGAMENTO_DIVERGENTE", entidade_id="pay-1")]),
            _Rows(rows=[("pay-2", "OS-2026-00001")]),
            _Rows(rows=[("tx-1", "OS-2026-00002")]),
            SimpleNamespace(one=lambda: (bloqueado, retido)),
        ])
        return db

    async def test_sends_one_email_with_each_problem_once(self):
        total = await alerts.report_payment_problems(self._db(), datetime.utcnow())

        self.assertEqual(total, 3)  # a divergência repetida da mesma cobrança conta uma vez
        self.send.assert_awaited_once()
        linhas = self.send.await_args.args[1]
        self.assertEqual(len(linhas), 3)
        self.assertTrue(any("OS-2026-00001" in linha for linha in linhas))
        self.assertTrue(any("OS-2026-00002" in linha for linha in linhas))

    async def test_same_problems_are_not_repeated_on_next_run(self):
        await alerts.report_payment_problems(self._db(), datetime.utcnow())
        total = await alerts.report_payment_problems(self._db(), datetime.utcnow())

        self.assertEqual(total, 0)
        self.send.assert_awaited_once()


class ReconciliationAlertTests(PaymentProblemsTests):
    async def test_alerts_when_blocked_balance_differs_from_held_payments(self):
        total = await alerts.report_payment_problems(
            self._db(bloqueado=Decimal("100.00"), retido=Decimal("90.00")), datetime.utcnow()
        )

        self.assertEqual(total, 4)
        self.assertTrue(any("Conferência financeira" in linha for linha in self.send.await_args.args[1]))


class PendingWithdrawalsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.redis = FakeRedis()
        self.send = AsyncMock(return_value=True)
        for p in (patch.object(alerts, "_redis", return_value=self.redis),
                  patch.object(alerts, "send_alert", self.send)):
            p.start()
            self.addCleanup(p.stop)

    def _db(self, *linhas):
        db = AsyncMock()
        db.execute = AsyncMock(return_value=_Rows(rows=list(linhas)))
        return db

    def _saque(self, id="saque-1", valor="1500.50"):
        return SimpleNamespace(id=id, valor=Decimal(valor), solicitado_em=datetime(2026, 11, 4, 15, 0))

    async def test_one_email_lists_each_withdrawal_with_masked_key(self):
        total = await alerts.report_pending_withdrawals(self._db(
            (self._saque(), "Ana", "CPF", "52998224725"),
            (self._saque("saque-2", "20.00"), "Bia", "EMAIL", "bia@example.com"),
        ))

        self.assertEqual(total, 2)
        self.send.assert_awaited_once()
        texto = " ".join(self.send.await_args.args[1])
        self.assertIn("R$ 1500,50 para Ana", texto)
        self.assertIn("04/11/2026 às 12:00", texto)  # horário de Brasília
        self.assertIn("saque-2", texto)
        self.assertIn("2 dias úteis", texto)
        self.assertNotIn("52998224725", texto)
        self.assertNotIn("bia@example.com", texto)

    async def test_same_withdrawal_is_not_repeated_on_next_run(self):
        linha = (self._saque(), "Ana", "CPF", "52998224725")
        await alerts.report_pending_withdrawals(self._db(linha))
        total = await alerts.report_pending_withdrawals(self._db(linha))

        self.assertEqual(total, 0)
        self.send.assert_awaited_once()

    async def test_nothing_pending_sends_nothing(self):
        self.assertEqual(await alerts.report_pending_withdrawals(self._db()), 0)
        self.send.assert_not_awaited()

    async def test_failed_send_is_retried_on_next_run(self):
        linha = (self._saque(), "Ana", "CPF", "52998224725")
        self.send.return_value = False
        self.assertEqual(await alerts.report_pending_withdrawals(self._db(linha)), 0)

        self.send.return_value = True
        self.assertEqual(await alerts.report_pending_withdrawals(self._db(linha)), 1)

    async def test_withdrawal_without_key_data_still_alerts(self):
        total = await alerts.report_pending_withdrawals(self._db((self._saque(), "Ana", None, None)))

        self.assertEqual(total, 1)
        self.assertIn("chave não informada", self.send.await_args.args[1][0])


class SendAlertTests(unittest.IsolatedAsyncioTestCase):
    async def test_sends_to_each_recipient(self):
        with patch.object(alerts.settings, "ALERT_EMAILS", "a@example.com, b@example.com"), \
             patch.object(alerts, "send_ops_alert", AsyncMock(return_value=True)) as send:
            self.assertTrue(await alerts.send_alert("assunto", ["linha"]))
        self.assertEqual([c.args[0] for c in send.await_args_list], ["a@example.com", "b@example.com"])

    async def test_without_recipients_only_logs(self):
        with patch.object(alerts.settings, "ALERT_EMAILS", ""), \
             patch.object(alerts, "send_ops_alert", AsyncMock()) as send:
            self.assertFalse(await alerts.send_alert("assunto", ["linha"]))
        send.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
