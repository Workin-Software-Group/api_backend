"""Entrega das mensagens do chat em tempo real entre os processos da API.

Cada processo do uvicorn guarda só os WebSockets conectados a ele. Para o cliente em um processo
receber a mensagem do prestador em outro, toda mensagem passa pelo Redis (pub/sub): quem envia
publica, e cada processo que tiver conexões escuta e entrega às suas.
"""
import asyncio
import json
import logging
from typing import Optional

import redis.asyncio as redis
from fastapi import WebSocket

from app.core.dependencies import redis_client

logger = logging.getLogger(__name__)

CHANNEL_PREFIX = "chat:mensagens:"
RECONNECT_SECONDS = 2
SUBSCRIBE_TIMEOUT_SECONDS = 2


class ConnectionManager:
    def __init__(self, client=redis_client):
        self._redis = client
        self.active_connections: dict[str, list[WebSocket]] = {}
        self._listener: Optional[asyncio.Task] = None
        self._subscribed = asyncio.Event()

    async def connect(self, chat_id: str, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.setdefault(chat_id, []).append(websocket)
        await self._ensure_listener()

    def disconnect(self, chat_id: str, websocket: WebSocket):
        if (
            chat_id in self.active_connections
            and websocket in self.active_connections[chat_id]
        ):
            self.active_connections[chat_id].remove(websocket)
            if not self.active_connections[chat_id]:
                del self.active_connections[chat_id]

    async def broadcast(self, chat_id: str, message: dict):
        try:
            await self._redis.publish(f"{CHANNEL_PREFIX}{chat_id}", json.dumps(message))
        except redis.RedisError:
            # Sem Redis, ao menos quem está neste processo recebe; o resto vê ao reabrir a conversa.
            logger.warning("Redis indisponível: mensagem do chat %s entregue só neste processo", chat_id)
            await self._deliver(chat_id, message)

    async def _deliver(self, chat_id: str, message: dict):
        for conn in list(self.active_connections.get(chat_id, [])):
            try:
                await conn.send_json(message)
            except Exception:
                self.disconnect(chat_id, conn)

    async def _ensure_listener(self):
        if self._listener is None or self._listener.done():
            self._subscribed.clear()
            self._listener = asyncio.create_task(self._listen())
        try:
            # Evita perder uma mensagem enviada logo depois de conectar.
            await asyncio.wait_for(self._subscribed.wait(), SUBSCRIBE_TIMEOUT_SECONDS)
        except asyncio.TimeoutError:
            logger.warning("Assinatura do chat no Redis ainda não confirmada")

    async def _listen(self):
        while True:
            pubsub = self._redis.pubsub()
            try:
                await pubsub.psubscribe(f"{CHANNEL_PREFIX}*")
                self._subscribed.set()
                async for item in pubsub.listen():
                    if item["type"] == "pmessage":
                        chat_id = item["channel"].removeprefix(CHANNEL_PREFIX)
                        await self._deliver(chat_id, json.loads(item["data"]))
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning("Escuta do chat no Redis caiu; reconectando", exc_info=True)
            finally:
                self._subscribed.clear()
                try:
                    await pubsub.aclose()
                except Exception:
                    pass
            await asyncio.sleep(RECONNECT_SECONDS)

    def stop(self):
        if self._listener is not None:
            self._listener.cancel()


manager = ConnectionManager()
