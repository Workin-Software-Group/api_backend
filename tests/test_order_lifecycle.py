import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from app.routers.orders import _order_query
from app.services.order_lifecycle import confirm_order_payment


class _Result:
    def __init__(self, value=None):
        self._value = value

    def scalar_one_or_none(self):
        return self._value


class OrderLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_payment_confirmation_updates_status_and_creates_chat(self):
        db = SimpleNamespace(
            execute=AsyncMock(return_value=_Result()),
            add=Mock(),
            flush=AsyncMock(),
        )
        order = SimpleNamespace(
            id="order-id", status="AGUARDANDO_PAGAMENTO", prestador_id=None, codigo_os="OS-2026-00001",
            data_agendada=None,
        )

        chat = await confirm_order_payment(db, order)

        self.assertEqual(order.status, "AGENDADO")
        self.assertEqual(chat.ordem_servico_id, order.id)
        db.add.assert_called_once_with(chat)
        db.flush.assert_awaited_once()

    async def test_payment_confirmation_reuses_existing_chat(self):
        existing_chat = SimpleNamespace(id="chat-id", ordem_servico_id="order-id")
        db = SimpleNamespace(
            execute=AsyncMock(return_value=_Result(existing_chat)),
            add=Mock(),
            flush=AsyncMock(),
        )
        order = SimpleNamespace(id="order-id", status="PAGAMENTO_CONFIRMADO")

        chat = await confirm_order_payment(db, order)

        self.assertIs(chat, existing_chat)
        db.add.assert_not_called()
        db.flush.assert_not_awaited()

    def test_order_action_query_eagerly_loads_response_relationships(self):
        statement = _order_query("order-id")
        loader_paths = [str(option.path) for option in statement._with_options]

        self.assertTrue(any("OrdemServico.chat" in path for path in loader_paths))
        self.assertTrue(
            any(
                "OrdemServico.prestador" in path and "Prestador.usuario" in path
                for path in loader_paths
            )
        )
        self.assertTrue(
            any(
                "OrdemServico.proposta" in path and "Solicitacao.endereco" in path
                for path in loader_paths
            )
        )


if __name__ == "__main__":
    unittest.main()
