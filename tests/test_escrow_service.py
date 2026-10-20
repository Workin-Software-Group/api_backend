import unittest
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from app.core.responses import AppError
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


def _held_tx(gateway="PIX", gateway_id="sim-123", total="100.00", prestador="85.00"):
    tx = SimpleNamespace(
        status="RETIDO",
        gateway=gateway,
        gateway_transaction_id=gateway_id,
        valor_total=Decimal(total),
        valor_prestador=Decimal(prestador),
    )
    return escrow.HeldPayment(valor_total=Decimal(total), transacao=tx)


class SettleOrderTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.provider_wallet = _wallet(saldo="10.00", bloqueado="85.00", id_="w-pres")
        self.client_wallet = _wallet(saldo="0", id_="w-cli")
        wallets = {"user-pres": self.provider_wallet, "cli-1": self.client_wallet}
        patcher = patch.object(escrow, "get_or_create_wallet", AsyncMock(side_effect=lambda db, uid: wallets[uid]))
        patcher.start()
        self.addCleanup(patcher.stop)
        fee = patch.object(escrow.settings, "PLATFORM_FEE_PERCENT", 15.0)
        fee.start()
        self.addCleanup(fee.stop)

    def _added(self, db, cls_name):
        return [c.args[0] for c in db.add.call_args_list if type(c.args[0]).__name__ == cls_name]

    async def test_release_credits_provider_and_unblocks(self):
        db = _db_with_prestador()
        held = _held_tx()

        s = await escrow.settle_order(db, _order(), held, Decimal("0"), escrow.DESTINO_GATEWAY, "Liberação")

        self.assertEqual(s.valor_prestador, 85.0)
        self.assertEqual(s.valor_plataforma, 15.0)
        self.assertEqual(s.valor_cliente, 0.0)
        self.assertEqual(self.provider_wallet.saldo, Decimal("95.00"))
        self.assertEqual(self.provider_wallet.saldo_bloqueado, Decimal("0"))
        self.assertEqual(held.transacao.status, "LIBERADO")
        self.assertEqual(self._added(db, "Transacao"), [])

    async def test_full_refund_to_wallet(self):
        db = _db_with_prestador()
        held = _held_tx()

        s = await escrow.settle_order(db, _order(), held, Decimal("100"), escrow.DESTINO_CARTEIRA, "Reembolso")

        self.assertEqual(s.valor_cliente, 100.0)
        self.assertEqual(s.valor_prestador, 0.0)
        self.assertEqual(s.status_reembolso, "REEMBOLSADO")
        self.assertEqual(self.client_wallet.saldo, Decimal("100.00"))
        self.assertEqual(self.provider_wallet.saldo, Decimal("10.00"))
        self.assertEqual(self.provider_wallet.saldo_bloqueado, Decimal("0"))
        self.assertEqual(held.transacao.status, "REEMBOLSADO")
        [refund] = self._added(db, "Transacao")
        self.assertEqual(refund.tipo, "REEMBOLSO")
        self.assertEqual(refund.valor_total, Decimal("100.00"))

    async def test_split_applies_fee_only_on_provider_share(self):
        db = _db_with_prestador()

        s = await escrow.settle_order(db, _order(), _held_tx(), Decimal("40"), escrow.DESTINO_CARTEIRA, "Divisão")

        self.assertEqual(s.valor_cliente, 40.0)
        self.assertEqual(s.valor_plataforma, 9.0)   # 15% de 60
        self.assertEqual(s.valor_prestador, 51.0)
        self.assertEqual(s.valor_cliente + s.valor_plataforma + s.valor_prestador, s.valor_total)

    async def test_simulated_payment_refunds_immediately_on_gateway(self):
        db = _db_with_prestador()

        s = await escrow.settle_order(db, _order(), _held_tx(), Decimal("100"), escrow.DESTINO_GATEWAY, "Reembolso")

        self.assertEqual(s.status_reembolso, "REEMBOLSADO")

    async def test_unknown_gateway_refund_is_left_pending_for_manual_action(self):
        db = _db_with_prestador()
        held = _held_tx(gateway="BOLETO", gateway_id="abc")

        s = await escrow.settle_order(db, _order(), held, Decimal("100"), escrow.DESTINO_GATEWAY, "Reembolso")

        self.assertEqual(s.status_reembolso, "PENDENTE")
        [refund] = self._added(db, "Transacao")
        self.assertEqual(refund.status, "PENDENTE")

    async def test_mercadopago_flow_does_not_touch_blocked_balance(self):
        # O fluxo Mercado Pago não bloqueia valor na carteira ao pagar, então não pode desbloquear.
        db = _db_with_prestador()
        payment = SimpleNamespace(mp_order_id="ORD1", status=None, amount=Decimal("100.00"))
        held = escrow.HeldPayment(valor_total=Decimal("100.00"), payment=payment)

        await escrow.settle_order(db, _order(), held, Decimal("0"), escrow.DESTINO_GATEWAY, "Liberação")

        self.assertEqual(self.provider_wallet.saldo_bloqueado, Decimal("85.00"))
        self.assertEqual(self.provider_wallet.saldo, Decimal("95.00"))

    async def test_rejects_percent_out_of_range(self):
        with self.assertRaises(AppError):
            await escrow.settle_order(
                _db_with_prestador(), _order(), _held_tx(), Decimal("101"), escrow.DESTINO_CARTEIRA, "x"
            )


if __name__ == "__main__":
    unittest.main()
