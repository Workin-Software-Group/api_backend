import json
import unittest
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from pydantic import ValidationError

from app.core import dependencies
from app.core.responses import AppError
from app.routers.admin import orders, withdrawals
from app.schemas.admin import (
    AdminNotificationRequest,
    AdminOrderStatusUpdate,
    AdminReasonRequest,
    ReportResolveRequest,
    WithdrawalRejectRequest,
)
from app.services.admin import parse_cursor

ADMIN = SimpleNamespace(id="admin-1", is_admin=True)


def _db_returning(*objs):
    """Cada db.execute devolve o próximo objeto da lista em scalar_one_or_none()."""
    db = AsyncMock()
    db.add = MagicMock()
    results = []
    for obj in objs:
        r = MagicMock()
        r.scalar_one_or_none = (lambda o: lambda: o)(obj)
        r.scalars.return_value.first.return_value = obj
        results.append(r)
    db.execute = AsyncMock(side_effect=results)
    return db


def _body(response):
    return json.loads(response.body)


class OrderGuardTests(unittest.IsolatedAsyncioTestCase):
    async def test_force_status_refuses_order_in_dispute(self):
        order = SimpleNamespace(id="os-1", status="EM_DISPUTA")
        db = _db_returning(order)

        resp = await orders.force_order_status(
            "os-1", AdminOrderStatusUpdate(status="CONCLUIDO", motivo="travada"), admin=ADMIN, db=db
        )

        self.assertEqual(resp.status_code, 409)
        self.assertEqual(_body(resp)["error"]["code"], "DISPUTE_OPEN")
        db.commit.assert_not_awaited()

    async def test_force_status_refuses_terminal_order(self):
        db = _db_returning(SimpleNamespace(id="os-1", status="FINALIZADO"))

        resp = await orders.force_order_status(
            "os-1", AdminOrderStatusUpdate(status="CONCLUIDO", motivo="reabrir"), admin=ADMIN, db=db
        )

        self.assertEqual(resp.status_code, 400)

    def test_force_status_cannot_target_financial_statuses(self):
        for status in ("FINALIZADO", "CANCELADO", "EM_DISPUTA"):
            with self.assertRaises(ValidationError):
                AdminOrderStatusUpdate(status=status, motivo="xxx")

    async def test_release_without_held_payment_returns_conflict(self):
        order = SimpleNamespace(id="os-1", status="CONCLUIDO", codigo_os="OS-1")
        db = _db_returning(order)

        with patch.object(orders.escrow, "find_held_payment", AsyncMock(return_value=None)):
            resp = await orders.release_escrow("os-1", AdminReasonRequest(motivo="cliente sumiu"), admin=ADMIN, db=db)

        self.assertEqual(resp.status_code, 409)
        self.assertEqual(_body(resp)["error"]["code"], "NO_HELD_PAYMENT")
        db.commit.assert_not_awaited()

    async def test_release_settles_and_finalizes(self):
        order = SimpleNamespace(id="os-1", status="CONCLUIDO", codigo_os="OS-1", prestador_id="p", cliente_id="c",
                                proposta_id=None, valor_final=Decimal("100"), data_agendada=None, data_inicio=None,
                                data_fim=None, cliente_aprovou=False, criado_em=None)
        db = _db_returning(order, "user-prestador")
        settlement = SimpleNamespace(to_dict=lambda: {"valor_prestador": 85.0})

        with patch.object(orders.escrow, "find_held_payment", AsyncMock(return_value=object())), \
             patch.object(orders.escrow, "settle_order", AsyncMock(return_value=settlement)) as settle:
            resp = await orders.release_escrow("os-1", AdminReasonRequest(motivo="cliente sumiu"), admin=ADMIN, db=db)

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(order.status, "FINALIZADO")
        self.assertEqual(settle.await_args.args[3], Decimal("0"))
        self.assertEqual(_body(resp)["data"]["financeiro"], {"valor_prestador": 85.0})
        db.commit.assert_awaited()


class WithdrawalTests(unittest.IsolatedAsyncioTestCase):
    def _saque(self, **extra):
        return SimpleNamespace(id="s-1", usuario_id="u-1", valor=Decimal("50.00"), status="SOLICITADO",
                               conta_bancaria_id="cb-1", codigo_transferencia=None, motivo_falha=None,
                               solicitado_em=None, processado_em=None, **extra)

    def test_list_item_shows_who_receives_and_the_full_pix_key(self):
        conta = SimpleNamespace(id="cb-1", banco="PIX", agencia="-", conta="-", digito=None, tipo_conta="PIX",
                                chave_pix="11987654321", tipo_chave_pix="CELULAR", titular="Ana",
                                cpf_cnpj="52998224725", is_verificada=False, is_bloqueada=False)

        item = withdrawals._saque_com_destino(self._saque(usuario=SimpleNamespace(nome="Ana"), conta_bancaria=conta))

        self.assertEqual(item["usuario_nome"], "Ana")
        self.assertEqual(item["conta_bancaria"]["chave_pix"], "11987654321")
        self.assertEqual(item["conta_bancaria"]["tipo_chave_pix"], "CELULAR")

    def test_list_item_without_account_keeps_the_field_as_null(self):
        item = withdrawals._saque_com_destino(self._saque(usuario=None, conta_bancaria=None))

        self.assertIsNone(item["usuario_nome"])
        self.assertIsNone(item["conta_bancaria"])

    async def test_approve_refuses_blocked_bank_account(self):
        saque = SimpleNamespace(id="s-1", status="SOLICITADO", conta_bancaria_id="cb-1")
        conta = SimpleNamespace(id="cb-1", is_bloqueada=True)
        db = _db_returning(saque, conta)

        resp = await withdrawals.approve_withdrawal("s-1", AdminReasonRequest(motivo="conferido"), admin=ADMIN, db=db)

        self.assertEqual(resp.status_code, 409)
        self.assertEqual(saque.status, "SOLICITADO")

    async def test_reject_returns_amount_to_wallet(self):
        saque = SimpleNamespace(id="s-1", usuario_id="u-1", status="EM_PROCESSAMENTO", valor=Decimal("50.00"),
                                conta_bancaria_id="cb-1", codigo_transferencia=None, motivo_falha=None,
                                solicitado_em=None, processado_em=None)
        wallet = SimpleNamespace(id="w-1", saldo=Decimal("10.00"), saldo_bloqueado=Decimal("0"))
        db = _db_returning(saque)

        with patch.object(withdrawals.escrow, "get_or_create_wallet", AsyncMock(return_value=wallet)):
            resp = await withdrawals.reject_withdrawal(
                "s-1", WithdrawalRejectRequest(status="FALHOU", motivo="conta encerrada"), admin=ADMIN, db=db
            )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(saque.status, "FALHOU")
        self.assertEqual(wallet.saldo, Decimal("60.00"))
        self.assertEqual(_body(resp)["data"]["valor_estornado"], 50.0)

    async def test_reject_refuses_finished_withdrawal(self):
        db = _db_returning(SimpleNamespace(id="s-1", status="CONCLUIDO"))

        resp = await withdrawals.reject_withdrawal(
            "s-1", WithdrawalRejectRequest(motivo="tarde demais"), admin=ADMIN, db=db
        )

        self.assertEqual(resp.status_code, 400)


class SchemaValidationTests(unittest.TestCase):
    def test_write_actions_require_reason(self):
        with self.assertRaises(ValidationError):
            AdminReasonRequest(motivo="")

    def test_report_suspension_requires_upheld_decision(self):
        with self.assertRaises(ValidationError):
            ReportResolveRequest(decisao="IMPROCEDENTE", suspender_prestador=True)
        ReportResolveRequest(decisao="PROCEDENTE", suspender_prestador=True)

    def test_notification_needs_exactly_one_target(self):
        with self.assertRaises(ValidationError):
            AdminNotificationRequest(titulo="Oi")
        with self.assertRaises(ValidationError):
            AdminNotificationRequest(titulo="Oi", broadcast=True, usuario_ids=["u1"])
        AdminNotificationRequest(titulo="Oi", broadcast=True)

    def test_invalid_cursor_is_rejected(self):
        with self.assertRaises(AppError):
            parse_cursor("ontem")
        self.assertIsNotNone(parse_cursor("2026-10-19T10:00:00"))


class SessionRevocationTests(unittest.IsolatedAsyncioTestCase):
    async def test_tokens_issued_before_revocation_are_rejected(self):
        with patch.object(dependencies, "redis_client") as redis:
            redis.get = AsyncMock(return_value="1000")
            self.assertTrue(await dependencies.is_session_revoked("u", 999))
            self.assertTrue(await dependencies.is_session_revoked("u", None))
            self.assertFalse(await dependencies.is_session_revoked("u", 1001))

    async def test_no_revocation_means_valid(self):
        with patch.object(dependencies, "redis_client") as redis:
            redis.get = AsyncMock(return_value=None)
            self.assertFalse(await dependencies.is_session_revoked("u", None))


if __name__ == "__main__":
    unittest.main()
