import asyncio
import json
import unittest
from unittest.mock import AsyncMock, MagicMock

import redis.asyncio as redis

from app.services.chat_realtime import CHANNEL_PREFIX, ConnectionManager


def _socket():
    ws = MagicMock()
    ws.accept = AsyncMock()
    ws.send_json = AsyncMock()
    return ws


class FakeBus:
    """Redis pub/sub em memória, compartilhado entre os 'processos' do teste."""

    def __init__(self):
        self.filas: list[asyncio.Queue] = []

    def client(self):
        return FakeClient(self)


class FakeClient:
    def __init__(self, bus):
        self.bus = bus

    async def publish(self, channel, data):
        for fila in self.bus.filas:
            fila.put_nowait({"type": "pmessage", "channel": channel, "data": data})

    def pubsub(self):
        return FakePubSub(self.bus)


class FakePubSub:
    def __init__(self, bus):
        self.bus = bus
        self.fila = asyncio.Queue()

    async def psubscribe(self, _):
        self.bus.filas.append(self.fila)

    async def listen(self):
        yield {"type": "psubscribe", "channel": "x", "data": 1}
        while True:
            yield await self.fila.get()

    async def aclose(self):
        self.bus.filas.remove(self.fila)


class ChatRealtimeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.bus = FakeBus()
        self.processo_1 = ConnectionManager(self.bus.client())
        self.processo_2 = ConnectionManager(self.bus.client())
        self.addCleanup(self.processo_1.stop)
        self.addCleanup(self.processo_2.stop)

    async def _esperar(self, condicao):
        for _ in range(100):
            if condicao():
                return
            await asyncio.sleep(0.01)
        self.fail("condição não atendida")

    async def test_message_reaches_socket_connected_to_other_process(self):
        cliente, prestador = _socket(), _socket()
        await self.processo_1.connect("chat-1", cliente)
        await self.processo_2.connect("chat-1", prestador)

        await self.processo_1.broadcast("chat-1", {"id": "m1"})

        await self._esperar(lambda: cliente.send_json.await_count and prestador.send_json.await_count)
        cliente.send_json.assert_awaited_once_with({"id": "m1"})
        prestador.send_json.assert_awaited_once_with({"id": "m1"})

    async def test_other_chats_do_not_receive(self):
        outro = _socket()
        ouvinte = _socket()
        await self.processo_1.connect("chat-outro", outro)
        await self.processo_2.connect("chat-1", ouvinte)

        await self.processo_2.broadcast("chat-1", {"id": "m1"})

        await self._esperar(lambda: ouvinte.send_json.await_count)
        outro.send_json.assert_not_awaited()

    async def test_dead_socket_is_removed_and_others_still_receive(self):
        morto, vivo = _socket(), _socket()
        morto.send_json.side_effect = RuntimeError("fechado")
        await self.processo_1.connect("chat-1", morto)
        await self.processo_1.connect("chat-1", vivo)

        await self.processo_2.broadcast("chat-1", {"id": "m1"})

        await self._esperar(lambda: vivo.send_json.await_count)
        self.assertEqual(self.processo_1.active_connections["chat-1"], [vivo])

    async def test_redis_down_still_delivers_locally(self):
        client = MagicMock()
        client.publish = AsyncMock(side_effect=redis.ConnectionError("down"))
        manager = ConnectionManager(client)
        ws = _socket()
        manager.active_connections["chat-1"] = [ws]

        await manager.broadcast("chat-1", {"id": "m1"})

        ws.send_json.assert_awaited_once_with({"id": "m1"})

    async def test_uses_chat_id_from_channel(self):
        client = MagicMock()
        client.publish = AsyncMock()
        await ConnectionManager(client).broadcast("abc", {"id": "m1"})
        client.publish.assert_awaited_once_with(f"{CHANNEL_PREFIX}abc", json.dumps({"id": "m1"}))


if __name__ == "__main__":
    unittest.main()
