from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from datetime import datetime, timezone
from app.core.database import get_db
from app.core.security import hash_password, verify_password, create_access_token, create_refresh_token, decode_token
from app.core.dependencies import blacklist_token, redis_client
from app.core.config import settings
from app.models.models import Usuario, Prestador, Carteira
from app.schemas.auth import (
    RegisterRequest, LoginRequest, RefreshRequest, LogoutRequest,
    ForgotPasswordRequest, ResetPasswordRequest, LoginResponse, UsuarioBasico,
)
from app.core.responses import success_response, error_response
from jose import JWTError
import secrets

router = APIRouter()


@router.post("/register", status_code=201)
async def register(body: RegisterRequest, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Usuario).where(Usuario.email == body.email))
    if result.scalar_one_or_none():
        return error_response("EMAIL_TAKEN", "E-mail já cadastrado", field="email", status_code=409)

    user = Usuario(
        nome=body.nome,
        email=body.email,
        telefone=body.telefone,
        senha_hash=hash_password(body.senha),
        tipo_usuario=body.tipo_usuario.value,
    )
    db.add(user)
    await db.flush()

    # Create wallet
    wallet = Carteira(usuario_id=user.id, saldo=0, saldo_bloqueado=0)
    db.add(wallet)

    # Create prestador profile if needed
    if body.tipo_usuario.value in ("PRESTADOR", "AMBOS"):
        prestador = Prestador(usuario_id=user.id)
        db.add(prestador)

    await db.commit()
    await db.refresh(user)

    access_token = create_access_token(user.id)
    refresh_token = create_refresh_token(user.id)

    expire_seconds = settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400
    await redis_client.setex(f"refresh:{refresh_token}", expire_seconds, user.id)

    return success_response(
        {
            "access_token": access_token,
            "refresh_token": refresh_token,
            "usuario": {
                "id": user.id,
                "nome": user.nome,
                "email": user.email,
                "tipo_usuario": user.tipo_usuario,
                "foto_perfil": user.foto_perfil,
            },
        },
        status_code=201,
    )


@router.post("/login")
async def login(body: LoginRequest, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Usuario).where(Usuario.email == body.email))
    user = result.scalar_one_or_none()

    if not user or not verify_password(body.senha, user.senha_hash):
        return error_response("INVALID_CREDENTIALS", "E-mail ou senha inválidos", status_code=401)

    if not user.is_ativo:
        return error_response("ACCOUNT_INACTIVE", "Conta inativa", status_code=403)

    user.ultimo_login = datetime.now(timezone.utc)
    await db.commit()

    access_token = create_access_token(user.id)
    refresh_token = create_refresh_token(user.id)

    expire_seconds = settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400
    await redis_client.setex(f"refresh:{refresh_token}", expire_seconds, user.id)

    return success_response(
        {
            "access_token": access_token,
            "refresh_token": refresh_token,
            "usuario": {
                "id": user.id,
                "nome": user.nome,
                "email": user.email,
                "tipo_usuario": user.tipo_usuario,
                "foto_perfil": user.foto_perfil,
            },
        }
    )


@router.post("/refresh")
async def refresh(body: RefreshRequest, db: AsyncSession = Depends(get_db)):
    try:
        payload = decode_token(body.refresh_token)
        if payload.get("type") != "refresh":
            return error_response("INVALID_TOKEN", "Token inválido", status_code=401)
        user_id = payload.get("sub")
    except JWTError:
        return error_response("INVALID_TOKEN", "Token inválido ou expirado", status_code=401)

    stored = await redis_client.get(f"refresh:{body.refresh_token}")
    if not stored:
        return error_response("TOKEN_REVOKED", "Token revogado ou expirado", status_code=401)

    result = await db.execute(select(Usuario).where(Usuario.id == user_id))
    user = result.scalar_one_or_none()
    if not user or not user.is_ativo:
        return error_response("USER_NOT_FOUND", "Usuário não encontrado", status_code=401)

    # Rotate refresh token
    await redis_client.delete(f"refresh:{body.refresh_token}")
    new_access = create_access_token(user.id)
    new_refresh = create_refresh_token(user.id)
    expire_seconds = settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400
    await redis_client.setex(f"refresh:{new_refresh}", expire_seconds, user.id)

    return success_response({"access_token": new_access, "refresh_token": new_refresh})


@router.post("/logout")
async def logout(body: LogoutRequest, db: AsyncSession = Depends(get_db)):
    try:
        payload = decode_token(body.refresh_token)
        if payload.get("type") == "refresh":
            await redis_client.delete(f"refresh:{body.refresh_token}")
            await blacklist_token(body.refresh_token)
    except JWTError:
        pass
    return success_response({"message": "Logout realizado com sucesso"})


@router.post("/forgot-password")
async def forgot_password(body: ForgotPasswordRequest, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Usuario).where(Usuario.email == body.email))
    user = result.scalar_one_or_none()

    # Always return success to avoid email enumeration
    if user:
        reset_token = secrets.token_urlsafe(32)
        await redis_client.setex(f"reset:{reset_token}", 3600, user.id)
        # In production: send email with reset link containing reset_token
        # send_reset_email(user.email, reset_token)

    return success_response({"message": "Se o e-mail existir, você receberá as instruções em breve"})


@router.post("/reset-password")
async def reset_password(body: ResetPasswordRequest, db: AsyncSession = Depends(get_db)):
    user_id = await redis_client.get(f"reset:{body.token}")
    if not user_id:
        return error_response("INVALID_TOKEN", "Token inválido ou expirado", status_code=400)

    result = await db.execute(select(Usuario).where(Usuario.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        return error_response("USER_NOT_FOUND", "Usuário não encontrado", status_code=404)

    user.senha_hash = hash_password(body.nova_senha)
    await redis_client.delete(f"reset:{body.token}")
    await db.commit()

    return success_response({"message": "Senha redefinida com sucesso"})
