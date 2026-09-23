import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace

from app.routers.chats import _chat_to_dict


class ChatsRouterTests(unittest.TestCase):
    def setUp(self):
        self.client = SimpleNamespace(
            id="client-id",
            nome="Cliente",
            foto_perfil="https://example.com/client.jpg",
        )
        provider_user = SimpleNamespace(
            id="provider-user-id",
            nome="Prestador",
            foto_perfil="https://example.com/provider.jpg",
        )
        provider = SimpleNamespace(id="provider-id", usuario=provider_user)
        order = SimpleNamespace(
            cliente_id=self.client.id,
            cliente=self.client,
            prestador=provider,
            codigo_os="OS-2026-00001",
        )
        older = SimpleNamespace(
            remetente_id=provider_user.id,
            mensagem="Primeira",
            visualizada=False,
            criado_em=datetime.now() - timedelta(minutes=1),
        )
        latest = SimpleNamespace(
            remetente_id=provider_user.id,
            mensagem="Mensagem mais recente",
            visualizada=False,
            criado_em=datetime.now(),
        )
        self.chat = SimpleNamespace(
            id="chat-id",
            ordem_servico_id="order-id",
            ordem_servico=order,
            mensagens=[latest, older],
            criado_em=datetime.now(),
        )

    def test_client_receives_provider_identity_and_message_summary(self):
        data = _chat_to_dict(self.chat, self.client)

        self.assertEqual(data["outro_nome"], "Prestador")
        self.assertEqual(data["outra_foto"], "https://example.com/provider.jpg")
        self.assertEqual(data["codigo_os"], "OS-2026-00001")
        self.assertEqual(data["ultima_mensagem"], "Mensagem mais recente")
        self.assertEqual(data["unread_count"], 2)

    def test_provider_receives_client_identity(self):
        provider_user = self.chat.ordem_servico.prestador.usuario

        data = _chat_to_dict(self.chat, provider_user)

        self.assertEqual(data["outro_nome"], "Cliente")
        self.assertEqual(data["outra_foto"], "https://example.com/client.jpg")


if __name__ == "__main__":
    unittest.main()
