from datetime import datetime, timezone
from typing import Optional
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
        issued_at = payload.get("iat")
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
    if await is_session_revoked(user_id, issued_at):
        raise HTTPException(
            status_code=401,
            detail={"code": "TOKEN_REVOKED", "message": "Sessão encerrada pelo administrador"},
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


async def revoke_user_sessions(user_id: str) -> None:
    """Invalida todos os tokens (access e refresh) emitidos até agora para o usuário."""
    now = int(datetime.now(timezone.utc).timestamp())
    expires_in = settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400
    await redis_client.setex(f"sessions_revoked_before:{user_id}", expires_in, str(now))


async def is_session_revoked(user_id: str, issued_at: Optional[int]) -> bool:
    revoked_before = await redis_client.get(f"sessions_revoked_before:{user_id}")
    if revoked_before is None:
        return False
    # Tokens antigos não têm "iat": são tratados como emitidos antes da revogação.
    return issued_at is None or int(issued_at) <= int(revoked_before)
