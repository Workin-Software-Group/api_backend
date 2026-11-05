"""Limite de tentativas de login, por conta e por IP (contadores no Redis).

Conta só as tentativas erradas. Sem Redis o login continua funcionando: derrubar a entrada de
todos os usuários seria pior do que ficar alguns minutos sem o limite.
"""
import logging
from typing import Optional

import redis.asyncio as redis

from app.core.config import settings
from app.core.dependencies import redis_client

logger = logging.getLogger(__name__)


def _keys(email: str, ip: Optional[str]) -> list[tuple[str, int]]:
    chaves = [(f"login:falhas:conta:{email.strip().lower()}", settings.LOGIN_MAX_ATTEMPTS)]
    if ip:
        chaves.append((f"login:falhas:ip:{ip}", settings.LOGIN_MAX_ATTEMPTS_PER_IP))
    return chaves


async def is_blocked(email: str, ip: Optional[str]) -> bool:
    try:
        for chave, limite in _keys(email, ip):
            if int(await redis_client.get(chave) or 0) >= limite:
                return True
    except redis.RedisError:
        logger.warning("Redis indisponível: limite de login desligado nesta tentativa")
    return False


async def register_failure(email: str, ip: Optional[str]) -> None:
    try:
        for chave, _ in _keys(email, ip):
            if await redis_client.incr(chave) == 1:
                await redis_client.expire(chave, settings.LOGIN_LOCK_MINUTES * 60)
    except redis.RedisError:
        logger.warning("Redis indisponível: tentativa de login errada não contabilizada")


async def clear_account(email: str) -> None:
    try:
        await redis_client.delete(f"login:falhas:conta:{email.strip().lower()}")
    except redis.RedisError:
        pass
