import hashlib
import hmac
import time
import unittest
import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from app.core.responses import AppError
from app.integrations.mercadopago import signature
from app.integrations.mercadopago.client import MercadoPagoError, parse_order
from app.models.models import PaymentStatus
from app.services import payment as svc


def _payment(status=PaymentStatus.PENDING, capturado=False, **kw):
    data = dict(
        id="pay-1", order_id="os-1", mp_order_id="ORD01TESTE", mp_payment_id="PAY01TESTE",
        status=status, capturado=capturado,
        amount=Decimal("102.50"), valor_servico=Decimal("100.00"), taxa_cliente=Decimal("2.50"),
        valor_reembolsado=Decimal("0"), expira_em=datetime.utcnow() + timedelta(minutes=20),
        qr_code=None, qr_code_base64=None, ticket_url=None, mp_status=None, mp_status_detail=None,
        tarifa_gateway=None, aprovado_em=None,
    )
    data.update(kw)
    return SimpleNamespace(**data)


def _order(status="AGUARDANDO_PAGAMENTO"):
    return SimpleNamespace(id="os-1", codigo_os="OS-2026-00001", cliente_id="cli-1", prestador_id="pres-1",
                           status=status, valor_final=Decimal("100.00"))


def _mp_order(status="processed", detail="accredited", amount="102.50", order_id="ORD01TESTE",
              ref="pay-1", refunds=None):
    """Order no formato da API do Mercado Pago (valores como texto)."""
    return {
        "id": order_id,
        "type": "online",
        "status": status,
        "status_detail": detail,
        "external_reference": ref,
        "total_amount": amount,
        "last_updated_date": "2026-11-02T13:00:00.000000000Z",
        "transactions": {
            "payments": [{
                "id": "PAY01TESTE",
                "status": status,
                "status_detail": detail,
                "amount": amount,
                "date_of_expiration": "2026-11-02T13:30:00.000-03:00",
                "payment_method": {
                    "id": "pix", "type": "bank_transfer",
                    "qr_code": "00020126PIX", "qr_code_base64": "iVBOR", "ticket_url": "https://t",
                },
            }],
            "refunds": refunds or [],
        },
    }


def _state(**kw):
    return parse_order(_mp_order(**kw))


def _db(ja_capturado=0):
    db = AsyncMock()
    db.add = MagicMock()
    db.scalar = AsyncMock(return_value=ja_capturado)
    return db


class ParseOrderTests(unittest.TestCase):
    def test_reads_ids_values_and_pix_data(self):
        s = _state(status="action_required", detail="waiting_transfer")
        self.assertEqual((s.order_id, s.payment_id), ("ORD01TESTE", "PAY01TESTE"))
        self.assertEqual(s.total_amount, Decimal("102.50"))
        self.assertEqual((s.qr_code, s.qr_code_base64, s.ticket_url), ("00020126PIX", "iVBOR", "https://t"))
        self.assertEqual(s.expires_at, datetime(2026, 11, 2, 16, 30))  # -03:00 convertido para UTC

    def test_sums_only_successful_refunds(self):
        s = _state(refunds=[
            {"id": "REF1", "amount": "41.00", "status": "processed"},
            {"id": "REF2", "amount": "10.00", "status": "failed"},
        ])
        self.assertEqual(s.refunded_amount, Decimal("41.00"))
        self.assertEqual(s.refund_ids, ["REF1"])


class StatusTests(unittest.TestCase):
    def test_maps_order_statuses(self):
        m = svc.map_order_status
        self.assertEqual(m("action_required", "waiting_transfer"), PaymentStatus.PENDING)
        self.assertEqual(m("processed", "accredited"), PaymentStatus.APPROVED)
        self.assertEqual(m("processed", "partially_refunded"), PaymentStatus.APPROVED)
        self.assertEqual(m("processed", "refunded"), PaymentStatus.REFUNDED)
        self.assertEqual(m("refunded", "refunded"), PaymentStatus.REFUNDED)
        self.assertEqual(m("canceled", "expired"), PaymentStatus.CANCELLED)
        self.assertEqual(m("failed", "expired"), PaymentStatus.CANCELLED)
        self.assertEqual(m("failed", "failed"), PaymentStatus.REJECTED)
        self.assertEqual(m("charged_back", "settled"), PaymentStatus.CHARGED_BACK)

    def test_state_only_moves_forward(self):
        self.assertTrue(svc.can_transition(PaymentStatus.PENDING, PaymentStatus.APPROVED))
        self.assertTrue(svc.can_transition(PaymentStatus.CANCELLED, PaymentStatus.APPROVED))  # pagou no limite
        self.assertTrue(svc.can_transition(PaymentStatus.APPROVED, PaymentStatus.REFUNDED))
        self.assertFalse(svc.can_transition(PaymentStatus.APPROVED, PaymentStatus.PENDING))
        self.assertFalse(svc.can_transition(PaymentStatus.APPROVED, PaymentStatus.APPROVED))
        self.assertFalse(svc.can_transition(PaymentStatus.REFUNDED, PaymentStatus.APPROVED))


class SignatureTests(unittest.TestCase):
    SECRET = "segredo-teste"

    def _sign(self, data_id, request_id, ts):
        manifest = f"id:{data_id.lower()};request-id:{request_id};ts:{ts};"
        v1 = hmac.new(self.SECRET.encode(), manifest.encode(), hashlib.sha256).hexdigest()
        return f"ts={ts},v1={v1}"

    def setUp(self):
        p = patch.object(signature.settings, "MERCADOPAGO_WEBHOOK_SECRET", self.SECRET)
        p.start()
        self.addCleanup(p.stop)

    def test_accepts_valid_signature_with_lowercased_order_id(self):
        ts = str(int(time.time()))
        self.assertTrue(signature.is_valid_webhook_signature(self._sign("ORD01ABC", "req-1", ts), "req-1", "ORD01ABC"))

    def test_accepts_timestamp_in_milliseconds(self):
        ts = str(int(time.time() * 1000))
        self.assertTrue(signature.is_valid_webhook_signature(self._sign("ORD01ABC", "req-1", ts), "req-1", "ORD01ABC"))

    def test_rejects_tampered_id(self):
        ts = str(int(time.time()))
        self.assertFalse(signature.is_valid_webhook_signature(self._sign("ORD01ABC", "req-1", ts), "req-1", "ORD01ABD"))

    def test_rejects_old_timestamp(self):
        ts = str(int(time.time()) - 3600)
        self.assertFalse(signature.is_valid_webhook_signature(self._sign("ORD01ABC", "req-1", ts), "req-1", "ORD01ABC"))

    def test_rejects_when_secret_missing_or_header_malformed(self):
        self.assertFalse(signature.is_valid_webhook_signature("lixo", "req-1", "ORD01ABC"))
        with patch.object(signature.settings, "MERCADOPAGO_WEBHOOK_SECRET", ""):
            ts = str(int(time.time()))
            self.assertFalse(signature.is_valid_webhook_signature(self._sign("ORD01ABC", "req-1", ts), "req-1", "ORD01ABC"))


class ApplyGatewayStateTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.hold = AsyncMock()
        self.confirm = AsyncMock()
        for p in (patch.object(svc.escrow, "hold_payment", self.hold),
                  patch.object(svc, "confirm_order_payment", self.confirm)):
            p.start()
            self.addCleanup(p.stop)

    async def test_approval_captures_once_even_if_notified_twice(self):
        db, order, payment = _db(), _order(), _payment()

        self.assertTrue(await svc.apply_gateway_state(db, order, payment, _state()))
        self.assertFalse(await svc.apply_gateway_state(db, order, payment, _state()))

        self.hold.assert_awaited_once()
        self.confirm.assert_awaited_once()
        self.assertTrue(payment.capturado)
        self.assertEqual(payment.status, PaymentStatus.APPROVED)
        args, kwargs = self.hold.await_args
        self.assertEqual(args[3], "ORD01TESTE")  # a custódia referencia a order
        self.assertEqual(kwargs["valor_total"], Decimal("102.50"))
        self.assertEqual(kwargs["valor_plataforma"], Decimal("2.50"))
        self.assertEqual(kwargs["valor_prestador"], Decimal("100.00"))

    async def test_late_pending_notification_does_not_regress(self):
        db, order, payment = _db(), _order(), _payment(status=PaymentStatus.APPROVED, capturado=True)

        self.assertFalse(await svc.apply_gateway_state(
            db, order, payment, _state(status="action_required", detail="waiting_transfer")
        ))
        self.assertEqual(payment.status, PaymentStatus.APPROVED)
        self.hold.assert_not_awaited()

    async def test_second_payment_for_paid_order_is_refunded_not_captured(self):
        db, order, payment = _db(ja_capturado=1), _order(status="AGENDADO"), _payment()
        with patch.object(svc, "refund_uncaptured", AsyncMock()) as refund:
            await svc.apply_gateway_state(db, order, payment, _state())

        self.hold.assert_not_awaited()
        refund.assert_awaited_once_with(db, order, payment)
        self.assertFalse(payment.capturado)

    async def test_payment_for_cancelled_order_is_refunded(self):
        db, order, payment = _db(), _order(status="CANCELADO"), _payment()
        with patch.object(svc, "refund_uncaptured", AsyncMock()) as refund:
            await svc.apply_gateway_state(db, order, payment, _state())

        self.hold.assert_not_awaited()
        refund.assert_awaited_once()

    async def test_amount_divergence_is_ignored(self):
        db, order, payment = _db(), _order(), _payment()

        self.assertFalse(await svc.apply_gateway_state(db, order, payment, _state(amount="1.00")))
        self.assertEqual(payment.status, PaymentStatus.PENDING)
        self.hold.assert_not_awaited()

    async def test_foreign_order_or_reference_is_ignored(self):
        db, order, payment = _db(), _order(), _payment()

        self.assertFalse(await svc.apply_gateway_state(db, order, payment, _state(ref="outra")))
        self.assertFalse(await svc.apply_gateway_state(db, order, payment, _state(order_id="ORD99OUTRA")))
        self.hold.assert_not_awaited()


class _Result:
    def __init__(self, value):
        self._value = value

    def scalar_one_or_none(self):
        return self._value


class CreatePixTests(unittest.IsolatedAsyncioTestCase):
    def _cliente(self):
        return SimpleNamespace(nome="Maria Souza", email="maria@example.com", cpf=None)

    async def test_reuses_valid_pending_charge(self):
        pending = _payment()
        db = _db()
        db.execute = AsyncMock(return_value=_Result(pending))
        with patch.object(svc.mp_client, "create_order", MagicMock()) as create:
            result = await svc.create_or_reuse_pix(db, _order(), self._cliente())

        self.assertIs(result, pending)
        create.assert_not_called()

    async def test_creates_order_with_deterministic_key_and_id(self):
        db = _db(ja_capturado=None)  # max(tentativa) inexistente
        db.execute = AsyncMock(return_value=_Result(None))
        key = "pix:os-1:1"
        expected_id = str(uuid.uuid5(svc._PAYMENT_NAMESPACE, key))
        mp = _mp_order(status="action_required", detail="waiting_transfer", ref=expected_id)
        with patch.object(svc.settings, "PAYMENT_SIMULATION_ENABLED", False), \
             patch.object(svc.settings, "CLIENT_FEE_PERCENT", 2.5), \
             patch.object(svc.mp_client, "create_order", MagicMock(return_value=mp)) as create:
            payment = await svc.create_or_reuse_pix(db, _order(), self._cliente())

        body, sent_key = create.call_args.args
        self.assertEqual(sent_key, key)
        self.assertEqual(body["type"], "online")
        self.assertEqual(body["processing_mode"], "automatic")
        self.assertEqual(body["total_amount"], "102.50")
        self.assertEqual(body["external_reference"], expected_id)
        [pay] = body["transactions"]["payments"]
        self.assertEqual(pay["amount"], "102.50")
        self.assertEqual(pay["payment_method"], {"id": "pix", "type": "bank_transfer"})
        self.assertEqual(pay["expiration_time"], "PT30M")
        self.assertEqual(payment.id, expected_id)
        self.assertEqual((payment.mp_order_id, payment.mp_payment_id), ("ORD01TESTE", "PAY01TESTE"))
        self.assertEqual(payment.amount, Decimal("102.50"))
        self.assertEqual(payment.qr_code, "00020126PIX")
        self.assertEqual(payment.status, PaymentStatus.PENDING)

    async def test_recovers_order_when_idempotency_key_was_already_used(self):
        # Criação anterior chegou ao gateway, mas o commit local falhou: a nova tentativa usa a mesma
        # chave, recebe 409 e recupera a order pela referência externa em vez de travar o cliente.
        db = _db(ja_capturado=None)
        db.execute = AsyncMock(return_value=_Result(None))
        expected_id = str(uuid.uuid5(svc._PAYMENT_NAMESPACE, "pix:os-1:1"))
        existente = _mp_order(status="action_required", detail="waiting_transfer", ref=expected_id)
        usada = MercadoPagoError("x", 409, "idempotency_key_already_used")
        with patch.object(svc.settings, "PAYMENT_SIMULATION_ENABLED", False), \
             patch.object(svc.mp_client, "create_order", MagicMock(side_effect=usada)), \
             patch.object(svc.mp_client, "find_order_by_reference", MagicMock(return_value=existente)) as find:
            payment = await svc.create_or_reuse_pix(db, _order(), self._cliente())

        find.assert_called_once_with(expected_id)
        self.assertEqual(payment.mp_order_id, "ORD01TESTE")
        self.assertEqual(payment.status, PaymentStatus.PENDING)

    async def test_gateway_failure_does_not_persist_charge(self):
        db = _db(ja_capturado=None)
        db.execute = AsyncMock(return_value=_Result(None))
        with patch.object(svc.settings, "PAYMENT_SIMULATION_ENABLED", False), \
             patch.object(svc.mp_client, "create_order", MagicMock(side_effect=MercadoPagoError("x"))):
            with self.assertRaises(AppError):
                await svc.create_or_reuse_pix(db, _order(), self._cliente())
        db.add.assert_not_called()


if __name__ == "__main__":
    unittest.main()
