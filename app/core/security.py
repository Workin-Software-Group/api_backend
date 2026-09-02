import bcrypt
import uuid
from datetime import datetime, timedelta, timezone
from jose import jwt, JWTError
from app.core.config import settings


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=12)).decode()


def verify_password(plain: str, hashed: str) -> bool:
    return bcrypt.checkpw(plain.encode(), hashed.encode())


def _create_token(user_id: str, token_type: str, session_id: str, expires_in: timedelta) -> str:
    now = datetime.now(timezone.utc)
    expire = now + expires_in
    return jwt.encode(
        {
            "sub": user_id,
            "sid": session_id, # identifica a sessão
            "jti": str(uuid.uuid4()), # identificador único do token
            "iat": now,# momento de emissão
            "exp": expire,
            "type": token_type,
        },
        settings.JWT_SECRET,
        algorithm=settings.JWT_ALGORITHM,
    )


def create_access_token(user_id: str, session_id: str) -> str:
    return _create_token(
        user_id,
        "access",
        session_id,
        timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES),
    )


def create_refresh_token(user_id: str, session_id: str) -> str:
    return _create_token(
        user_id,
        "refresh",
        session_id,
        timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
    )


def decode_token(token: str) -> dict:
    return jwt.decode(token, settings.JWT_SECRET, algorithms=[settings.JWT_ALGORITHM])
