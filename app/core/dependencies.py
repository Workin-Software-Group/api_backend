from fastapi import Depends, HTTPException
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from jose import JWTError
from app.core.database import get_db
from app.core.security import decode_token
from app.models.models import Usuario
import redis.asyncio as redis
from app.core.config import settings

security = HTTPBearer()

redis_client = redis.from_url(settings.REDIS_URL, decode_responses=True)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    db: AsyncSession = Depends(get_db),
) -> Usuario:
    token = credentials.credentials
    try:
        payload = decode_token(token)
        if payload.get("type") != "access":
            raise HTTPException(
                status_code=401,
                detail={"code": "INVALID_TOKEN", "message": "Token inválido"},
            )
        user_id = payload.get("sub")
        session_id = payload.get("sid")
        if not user_id or not session_id:
            raise HTTPException(
                status_code=401,
                detail={"code": "INVALID_TOKEN", "message": "Token inválido"},
            )
    except JWTError:
        raise HTTPException(
            status_code=401,
            detail={"code": "INVALID_TOKEN", "message": "Token inválido ou expirado"},
        )

    blacklisted = await redis_client.exists(f"blacklist:{token}")
    if blacklisted:
        raise HTTPException(
            status_code=401,
            detail={"code": "TOKEN_REVOKED", "message": "Token revogado"},
        )

    if not await is_session_active(user_id, session_id):
        raise HTTPException(
            status_code=401,
            detail={"code": "SESSION_REVOKED", "message": "Sessão encerrada"},
        )

    result = await db.execute(
        select(Usuario)
        .where(Usuario.id == user_id)
        .options(selectinload(Usuario.prestador))
    )
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(
            status_code=401,
            detail={"code": "USER_NOT_FOUND", "message": "Usuário não encontrado"},
        )
    if not user.is_ativo:
        raise HTTPException(
            status_code=403,
            detail={"code": "ACCOUNT_INACTIVE", "message": "Conta inativa"},
        )
    user._session_id = session_id
    return user


async def get_current_admin(current_user: Usuario = Depends(get_current_user)) -> Usuario:
    if not current_user.is_admin:
        raise HTTPException(
            status_code=403,
            detail={"code": "FORBIDDEN", "message": "Acesso negado"},
        )
    return current_user


async def is_token_blacklisted(token: str) -> bool:
    return await redis_client.exists(f"blacklist:{token}") > 0


async def blacklist_token(token: str, expires_in: int = 2592000):
    await redis_client.setex(f"blacklist:{token}", expires_in, "1")


def _session_key(user_id: str, session_id: str) -> str:
    return f"session:{user_id}:{session_id}"


async def create_session(user_id: str, session_id: str):
    expires_in = settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400
    await redis_client.setex(_session_key(user_id, session_id), expires_in, "1")
    await redis_client.sadd(f"user_sessions:{user_id}", session_id)
    await redis_client.expire(f"user_sessions:{user_id}", expires_in)


async def is_session_active(user_id: str, session_id: str) -> bool:
    return await redis_client.exists(_session_key(user_id, session_id)) > 0


async def revoke_session(user_id: str, session_id: str):
    await redis_client.delete(_session_key(user_id, session_id))
    await redis_client.srem(f"user_sessions:{user_id}", session_id)


async def revoke_other_sessions(user_id: str, current_session_id: str):
    session_ids = await redis_client.smembers(f"user_sessions:{user_id}")
    for session_id in session_ids:
        if session_id != current_session_id:
            await revoke_session(user_id, session_id)


async def revoke_all_sessions(user_id: str):
    session_ids = await redis_client.smembers(f"user_sessions:{user_id}")
    for session_id in session_ids:
        await redis_client.delete(_session_key(user_id, session_id))
    await redis_client.delete(f"user_sessions:{user_id}")
