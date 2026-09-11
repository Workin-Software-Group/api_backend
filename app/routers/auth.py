from fastapi import APIRouter, Depends, HTTPException
import logging

logger = logging.getLogger(__name__)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from datetime import datetime, timedelta
import httpx
from app.core.database import get_db
from app.core.security import hash_password, verify_password, create_access_token, create_refresh_token, decode_token
from app.core.dependencies import blacklist_token, redis_client
from app.core.config import settings
from app.models.models import Usuario, Prestador, Carteira
from app.schemas.auth import (
    RegisterRequest, LoginRequest, RefreshRequest, LogoutRequest,
    ForgotPasswordRequest, VerifyCodeRequest, ResetPasswordRequest, LoginResponse, UsuarioBasico,
    GoogleLoginRequest, GoogleRegisterRequest,
)
from app.core.responses import success_response, error_response
from app.core.email import send_reset_password_email
from jose import JWTError
import random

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
                "cpf": user.cpf,
                "onboarding_cliente_concluido": user.onboarding_cliente_concluido,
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

    user.ultimo_login = datetime.utcnow()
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
                "cpf": user.cpf,
                "onboarding_cliente_concluido": user.onboarding_cliente_concluido,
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

    if user:
        codigo = str(random.randint(100000, 999999))
        user.reset_token = codigo
        user.reset_token_expires = datetime.utcnow() + timedelta(hours=1)
        await db.commit()
        await send_reset_password_email(to=user.email, codigo=codigo)

    return success_response({"message": "Se o e-mail existir, você receberá o código em breve"})


@router.post("/verify-reset-code")
async def verify_reset_code(body: VerifyCodeRequest, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Usuario).where(Usuario.email == body.email))
    user = result.scalar_one_or_none()

    if not user or user.reset_token != body.codigo:
        return error_response("INVALID_CODE", "Código inválido", status_code=400)

    if not user.reset_token_expires or datetime.utcnow() > user.reset_token_expires:
        return error_response("EXPIRED_CODE", "Código expirado", status_code=400)

    return success_response({"message": "Código válido"})


@router.post("/google")
async def google_login(body: GoogleLoginRequest, db: AsyncSession = Depends(get_db)):
    async with httpx.AsyncClient() as client:
        r = await client.get(
            "https://oauth2.googleapis.com/tokeninfo",
            params={"id_token": body.id_token},
        )

    if r.status_code != 200:
        return error_response("INVALID_TOKEN", "Token do Google inválido", status_code=401)

    token_data = r.json()

    if token_data.get("aud") != settings.GOOGLE_CLIENT_ID:
        return error_response("INVALID_TOKEN", "Token não autorizado", status_code=401)

    email = token_data.get("email")
    if not email:
        return error_response("INVALID_TOKEN", "E-mail não disponível no token", status_code=401)

    nome = token_data.get("name") or email.split("@")[0]
    foto = token_data.get("picture")

    result = await db.execute(select(Usuario).where(Usuario.email == email))
    user = result.scalar_one_or_none()

    if not user:
        return error_response(
            "USER_NOT_FOUND",
            "Nenhuma conta encontrada com este e-mail. Crie uma conta primeiro.",
            status_code=404,
        )

    if not user.is_ativo:
        return error_response("ACCOUNT_INACTIVE", "Conta inativa", status_code=403)

    if foto and user.foto_perfil != foto:
        user.foto_perfil = foto
    user.ultimo_login = datetime.utcnow()
    await db.commit()

    access_token = create_access_token(user.id)
    refresh_token = create_refresh_token(user.id)

    expire_seconds = settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400
    await redis_client.setex(f"refresh:{refresh_token}", expire_seconds, user.id)

    return success_response({
        "access_token": access_token,
        "refresh_token": refresh_token,
        "usuario": {
            "id": user.id,
            "nome": user.nome,
            "email": user.email,
            "tipo_usuario": user.tipo_usuario,
                "cpf": user.cpf,
                "onboarding_cliente_concluido": user.onboarding_cliente_concluido,
            "foto_perfil": user.foto_perfil,
        },
    })


@router.post("/google/register", status_code=201)
async def google_register(body: GoogleRegisterRequest, db: AsyncSession = Depends(get_db)):
    async with httpx.AsyncClient() as client:
        r = await client.get(
            "https://oauth2.googleapis.com/tokeninfo",
            params={"id_token": body.id_token},
        )

    if r.status_code != 200:
        return error_response("INVALID_TOKEN", "Token do Google inválido", status_code=401)

    token_data = r.json()

    if token_data.get("aud") != settings.GOOGLE_CLIENT_ID:
        return error_response("INVALID_TOKEN", "Token não autorizado", status_code=401)

    email = token_data.get("email")
    if not email:
        return error_response("INVALID_TOKEN", "E-mail não disponível no token", status_code=401)

    result = await db.execute(select(Usuario).where(Usuario.email == email))
    if result.scalar_one_or_none():
        return error_response("EMAIL_TAKEN", "E-mail já cadastrado", field="email", status_code=409)

    nome = token_data.get("name") or email.split("@")[0]
    foto = token_data.get("picture")

    user = Usuario(
        nome=nome,
        email=email,
        senha_hash=hash_password(secrets.token_urlsafe(32)),
        tipo_usuario=body.tipo_usuario.value,
        foto_perfil=foto,
        is_verificado=True,
        telefone=body.telefone,
    )
    db.add(user)
    await db.flush()

    wallet = Carteira(usuario_id=user.id, saldo=0, saldo_bloqueado=0)
    db.add(wallet)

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
                "cpf": user.cpf,
                "onboarding_cliente_concluido": user.onboarding_cliente_concluido,
                "foto_perfil": user.foto_perfil,
            },
        },
        status_code=201,
    )


@router.post("/reset-password")
async def reset_password(body: ResetPasswordRequest, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Usuario).where(Usuario.email == body.email))
    user = result.scalar_one_or_none()

    if not user or user.reset_token != body.codigo:
        return error_response("INVALID_CODE", "Código inválido", status_code=400)

    if not user.reset_token_expires or datetime.utcnow() > user.reset_token_expires:
        return error_response("EXPIRED_CODE", "Código expirado", status_code=400)

    user.senha_hash = hash_password(body.nova_senha)
    user.reset_token = None
    user.reset_token_expires = None
    await db.commit()

    return success_response({"message": "Senha redefinida com sucesso"})
