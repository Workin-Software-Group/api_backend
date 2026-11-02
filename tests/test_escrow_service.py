import unittest
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from app.core.responses import AppError
from app.models.models import PaymentStatus
from app.services import escrow


def _wallet(saldo="0", bloqueado="0", id_="w"):
    return SimpleNamespace(id=id_, saldo=Decimal(saldo), saldo_bloqueado=Decimal(bloqueado))


def _order():
    return SimpleNamespace(id="os-1", codigo_os="OS-2026-00001", prestador_id="pres-1", cliente_id="cli-1")


def _db_with_prestador():
    db = AsyncMock()
    db.add = MagicMock()
    result = MagicMock()
    result.scalar_one_or_none = lambda: SimpleNamespace(id="pres-1", usuario_id="user-pres")
    db.execute = AsyncMock(return_value=result)
    return db


def _payment(amount="102.50", reembolsado="0", mp_id="ORD01TESTE"):
    return SimpleNamespace(
        id="pay-1", mp_order_id=mp_id, mp_payment_id="PAY01TESTE", amount=Decimal(amount),
        valor_reembolsado=Decimal(reembolsado), status=PaymentStatus.APPROVED,
    )


def _held(gateway="MERCADOPAGO", gateway_id="ORD01TESTE", total="102.50", plataforma="2.50", prestador="100.00",
          payment=None):
    tx = SimpleNamespace(
        status="RETIDO",
        gateway=gateway,
        gateway_transaction_id=gateway_id,
        valor_total=Decimal(total),
        valor_plataforma=Decimal(plataforma),
        valor_prestador=Decimal(prestador),
    )
    return escrow.HeldPayment(transacao=tx, payment=payment)


class FeeTests(unittest.TestCase):
    def test_client_pays_service_plus_fee(self):
        with patch.object(escrow.settings, "CLIENT_FEE_PERCENT", 2.5):
            self.assertEqual(
                escrow.calcular_valores("100"), (Decimal("100.00"), Decimal("2.50"), Decimal("102.50"))
            )
            # 2,5% de 33,33 = 0,83325 -> 0,83
            self.assertEqual(
                escrow.calcular_valores("33.33"), (Decimal("33.33"), Decimal("0.83"), Decimal("34.16"))
            )


class SettleOrderTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.provider_wallet = _wallet(saldo="10.00", bloqueado="100.00", id_="w-pres")
        self.client_wallet = _wallet(saldo="0", id_="w-cli")
        wallets = {"user-pres": self.provider_wallet, "cli-1": self.client_wallet}
        patcher = patch.object(escrow, "get_or_create_wallet", AsyncMock(side_effect=lambda db, uid: wallets[uid]))
        patcher.start()
        self.addCleanup(patcher.stop)

    def _added(self, db, cls_name):
        return [c.args[0] for c in db.add.call_args_list if type(c.args[0]).__name__ == cls_name]

    async def test_release_gives_provider_full_service_value(self):
        db = _db_with_prestador()
        held = _held()

        s = await escrow.settle_order(db, _order(), held, Decimal("0"), escrow.DESTINO_GATEWAY, "Liberação")

        self.assertEqual(s.valor_prestador, 100.0)
        self.assertEqual(s.valor_plataforma, 2.5)
        self.assertEqual(s.valor_cliente, 0.0)
        self.assertEqual(self.provider_wallet.saldo, Decimal("110.00"))
        self.assertEqual(self.provider_wallet.saldo_bloqueado, Decimal("0"))
        self.assertEqual(held.transacao.status, "LIBERADO")
        self.assertEqual(self._added(db, "Transacao"), [])

    async def test_full_refund_to_wallet_returns_fee_too(self):
        db = _db_with_prestador()
        held = _held()

        s = await escrow.settle_order(db, _order(), held, Decimal("100"), escrow.DESTINO_CARTEIRA, "Reembolso")

        self.assertEqual(s.valor_cliente, 102.5)
        self.assertEqual(s.valor_prestador, 0.0)
        self.assertEqual(s.valor_plataforma, 0.0)
        self.assertEqual(self.client_wallet.saldo, Decimal("102.50"))
        self.assertEqual(self.provider_wallet.saldo, Decimal("10.00"))
        self.assertEqual(self.provider_wallet.saldo_bloqueado, Decimal("0"))
        self.assertEqual(held.transacao.status, "REEMBOLSADO")
        [refund] = self._added(db, "Transacao")
        self.assertEqual(refund.tipo, "REEMBOLSO")
        self.assertEqual(refund.valor_total, Decimal("102.50"))

    async def test_split_is_proportional_and_sums_to_total(self):
        db = _db_with_prestador()

        s = await escrow.settle_order(db, _order(), _held(), Decimal("40"), escrow.DESTINO_CARTEIRA, "Divisão")

        self.assertEqual(s.valor_cliente, 41.0)     # 40% de 102,50
        self.assertEqual(s.valor_prestador, 60.0)   # 60% de 100,00
        self.assertEqual(s.valor_plataforma, 1.5)   # 60% de 2,50
        self.assertEqual(s.valor_cliente + s.valor_plataforma + s.valor_prestador, s.valor_total)

    async def test_full_gateway_refund_uses_deterministic_key_and_marks_refunded(self):
        db = _db_with_prestador()
        payment = _payment()
        resposta = {"id": "ORD01TESTE", "transactions": {"refunds": [{"id": "REF01", "amount": "102.50"}]}}
        with patch.object(escrow.mp_client, "refund_order", MagicMock(return_value=resposta)) as refund:
            s = await escrow.settle_order(
                db, _order(), _held(payment=payment), Decimal("100"), escrow.DESTINO_GATEWAY, "Reembolso"
            )

        # Estorno total: sem pagamento nem valor (corpo vazio na API de Orders).
        refund.assert_called_once_with("ORD01TESTE", "refund:pay-1:0.00:102.50", None, None)
        self.assertEqual(s.status_reembolso, "REEMBOLSADO")
        self.assertEqual(payment.status, PaymentStatus.REFUNDED)
        self.assertEqual(payment.valor_reembolsado, Decimal("102.50"))
        [tx] = self._added(db, "Transacao")
        self.assertEqual(tx.gateway_transaction_id, "REF01")

    async def test_partial_gateway_refund_keeps_payment_approved(self):
        db = _db_with_prestador()
        payment = _payment()
        resposta = {"id": "ORD01TESTE", "transactions": {"refunds": [{"id": "REF01", "amount": "41.00"}]}}
        with patch.object(escrow.mp_client, "refund_order", MagicMock(return_value=resposta)) as refund:
            await escrow.settle_order(
                db, _order(), _held(payment=payment), Decimal("40"), escrow.DESTINO_GATEWAY, "Divisão"
            )

        refund.assert_called_once_with("ORD01TESTE", "refund:pay-1:0.00:41.00", "PAY01TESTE", "41.00")
        self.assertEqual(payment.status, PaymentStatus.APPROVED)
        self.assertEqual(payment.valor_reembolsado, Decimal("41.00"))

    async def test_gateway_failure_raises_without_touching_payment(self):
        from app.integrations.mercadopago.client import MercadoPagoError

        payment = _payment()
        with patch.object(escrow.mp_client, "refund_order", MagicMock(side_effect=MercadoPagoError("x", 500))):
            with self.assertRaises(AppError):
                await escrow.refund_gateway_payment(payment, Decimal("102.50"))
        self.assertEqual(payment.valor_reembolsado, Decimal("0"))
        self.assertEqual(payment.status, PaymentStatus.APPROVED)

    async def test_refund_cannot_exceed_paid_amount(self):
        with self.assertRaises(AppError):
            await escrow.refund_gateway_payment(_payment(reembolsado="100.00"), Decimal("10.00"))

    async def test_simulated_payment_refunds_without_gateway(self):
        db = _db_with_prestador()
        held = _held(gateway="SIMULACAO", gateway_id="sim-1", payment=_payment(mp_id="sim-1"))

        s = await escrow.settle_order(db, _order(), held, Decimal("100"), escrow.DESTINO_GATEWAY, "Reembolso")

        self.assertEqual(s.status_reembolso, "REEMBOLSADO")

    async def test_legacy_payment_without_gateway_charge_is_left_pending(self):
        db = _db_with_prestador()
        held = _held(gateway="BOLETO", gateway_id="abc")

        s = await escrow.settle_order(db, _order(), held, Decimal("100"), escrow.DESTINO_GATEWAY, "Reembolso")

        self.assertEqual(s.status_reembolso, "PENDENTE")
        [refund] = self._added(db, "Transacao")
        self.assertEqual(refund.status, "PENDENTE")

    async def test_rejects_percent_out_of_range(self):
        with self.assertRaises(AppError):
            await escrow.settle_order(
                _db_with_prestador(), _order(), _held(), Decimal("101"), escrow.DESTINO_CARTEIRA, "x"
            )


if __name__ == "__main__":
    unittest.main()
