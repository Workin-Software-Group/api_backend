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
