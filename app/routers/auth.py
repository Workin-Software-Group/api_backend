from fastapi import APIRouter, Depends, HTTPException, Request
import logging

logger = logging.getLogger(__name__)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from datetime import datetime, timedelta
import httpx
from app.core.database import get_db
from app.core.security import hash_password, verify_password, create_access_token, create_refresh_token, decode_token
from app.core.dependencies import blacklist_token, is_session_revoked, redis_client
from app.core.config import settings
from app.models.models import Usuario, Prestador, Carteira
from app.schemas.auth import (
    RegisterRequest, LoginRequest, RefreshRequest, LogoutRequest,
    ForgotPasswordRequest, VerifyCodeRequest, ResetPasswordRequest, LoginResponse, UsuarioBasico,
    GoogleLoginRequest, GoogleRegisterRequest, VerifyEmailRequest, ResendVerificationRequest,
)
from app.core.responses import success_response, error_response
from app.core.email import send_password_reset, send_verification_email
from app.core.validators import validar_cpf
from app.services import login_limit
from jose import JWTError
import hmac
import secrets

RESET_MAX_ATTEMPTS = 5
VERIFICATION_MAX_ATTEMPTS = 5

router = APIRouter()


def _gen_code() -> str:
    return str(secrets.randbelow(900000) + 100000)


@router.post("/register", status_code=201)
async def register(body: RegisterRequest, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Usuario).where(Usuario.email == body.email))
    if result.scalar_one_or_none():
        return error_response("EMAIL_TAKEN", "E-mail já cadastrado", field="email", status_code=409)

    if body.cpf:
        validar_cpf(body.cpf)

    codigo = _gen_code()
    user = Usuario(
        nome=body.nome,
        email=body.email,
        telefone=body.telefone,
        cpf=body.cpf,
        senha_hash=hash_password(body.senha),
        tipo_usuario=body.tipo_usuario.value,
        email_verificado=False,
        verification_code=codigo,
        verification_code_expires=datetime.utcnow() + timedelta(hours=1),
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

    email_enviado = await send_verification_email(to=user.email, nome=user.nome, codigo=codigo)
    if not email_enviado:
        logger.error(f"[Register] Falha ao enviar e-mail de verificação para {user.email}")

    return success_response(
        {
            "email": user.email,
            "email_enviado": email_enviado,
            "message": "Conta criada. Verifique seu e-mail para ativar o acesso.",
        },
        status_code=201,
    )


@router.post("/login")
async def login(body: LoginRequest, request: Request, db: AsyncSession = Depends(get_db)):
    # O Nginx sobrescreve X-Real-IP; sem ele a conexão viria sempre do próprio Nginx.
    ip = request.headers.get("x-real-ip") or (request.client.host if request.client else None)
    if await login_limit.is_blocked(body.email, ip):
        return error_response(
            "TOO_MANY_ATTEMPTS",
            f"Muitas tentativas. Aguarde {settings.LOGIN_LOCK_MINUTES} minutos ou redefina sua senha.",
            status_code=429,
        )

    result = await db.execute(select(Usuario).where(Usuario.email == body.email))
    user = result.scalar_one_or_none()

    if not user or not verify_password(body.senha, user.senha_hash):
        await login_limit.register_failure(body.email, ip)
        return error_response("INVALID_CREDENTIALS", "E-mail ou senha inválidos", status_code=401)

    await login_limit.clear_account(body.email)

    if not user.is_ativo:
        return error_response("ACCOUNT_INACTIVE", "Conta inativa", status_code=403)

    if not user.email_verificado:
        return error_response(
            "EMAIL_NOT_VERIFIED", "Confirme seu e-mail para continuar", field="email", status_code=403
        )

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
                "telefone": user.telefone,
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
    if not stored or await is_session_revoked(user_id, payload.get("iat")):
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
        codigo = str(secrets.randbelow(900000) + 100000)
        user.reset_token = codigo
        user.reset_token_expires = datetime.utcnow() + timedelta(hours=1)
        await db.commit()
        await redis_client.delete(f"reset_attempts:{user.email}")
        await send_password_reset(to=user.email, codigo=codigo)

    return success_response({"message": "Se o e-mail existir, você receberá o código em breve"})


async def _check_reset_attempts(email: str):
    attempts = await redis_client.incr(f"reset_attempts:{email}")
    if attempts == 1:
        await redis_client.expire(f"reset_attempts:{email}", 3600)
    return attempts <= RESET_MAX_ATTEMPTS


@router.post("/verify-reset-code")
async def verify_reset_code(body: VerifyCodeRequest, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Usuario).where(Usuario.email == body.email))
    user = result.scalar_one_or_none()

    if not await _check_reset_attempts(body.email):
        return error_response("TOO_MANY_ATTEMPTS", "Muitas tentativas. Solicite um novo código.", status_code=429)

    if not user or not hmac.compare_digest(user.reset_token or "", body.codigo):
        return error_response("INVALID_CODE", "Código inválido", status_code=400)

    if not user.reset_token_expires or datetime.utcnow() > user.reset_token_expires:
        return error_response("EXPIRED_CODE", "Código expirado", status_code=400)

    return success_response({"message": "Código válido"})


async def _check_verification_attempts(email: str):
    attempts = await redis_client.incr(f"verify_attempts:{email}")
    if attempts == 1:
        await redis_client.expire(f"verify_attempts:{email}", 3600)
    return attempts <= VERIFICATION_MAX_ATTEMPTS


@router.post("/verify-email", status_code=200)
async def verify_email(body: VerifyEmailRequest, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Usuario).where(Usuario.email == body.email))
    user = result.scalar_one_or_none()

    if not await _check_verification_attempts(body.email):
        return error_response("TOO_MANY_ATTEMPTS", "Muitas tentativas. Solicite um novo código.", status_code=429)

    if not user or not hmac.compare_digest(user.verification_code or "", body.codigo):
        return error_response("INVALID_CODE", "Código inválido", status_code=400)

    if not user.verification_code_expires or datetime.utcnow() > user.verification_code_expires:
        return error_response("EXPIRED_CODE", "Código expirado", status_code=400)

    user.email_verificado = True
    user.verification_code = None
    user.verification_code_expires = None
    user.ultimo_login = datetime.utcnow()
    await db.commit()
    await redis_client.delete(f"verify_attempts:{user.email}")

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
                "telefone": user.telefone,
                "cpf": user.cpf,
                "onboarding_cliente_concluido": user.onboarding_cliente_concluido,
                "foto_perfil": user.foto_perfil,
            },
        }
    )


@router.post("/resend-verification")
async def resend_verification(body: ResendVerificationRequest, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Usuario).where(Usuario.email == body.email))
    user = result.scalar_one_or_none()

    if user and not user.email_verificado:
        codigo = _gen_code()
        user.verification_code = codigo
        user.verification_code_expires = datetime.utcnow() + timedelta(hours=1)
        await db.commit()
        await redis_client.delete(f"verify_attempts:{user.email}")
        await send_verification_email(to=user.email, nome=user.nome, codigo=codigo)

    return success_response({"message": "Se o e-mail existir e não estiver verificado, você receberá um novo código"})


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
                "telefone": user.telefone,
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

    if body.cpf:
        validar_cpf(body.cpf)

    nome = token_data.get("name") or email.split("@")[0]
    foto = token_data.get("picture")

    user = Usuario(
        cpf=body.cpf,
        nome=nome,
        email=email,
        senha_hash=hash_password(secrets.token_urlsafe(32)),
        tipo_usuario=body.tipo_usuario.value,
        foto_perfil=foto,
        email_verificado=True,
        telefone=body.telefone,
        conta_google=True,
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
                "telefone": user.telefone,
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

    if not await _check_reset_attempts(body.email):
        return error_response("TOO_MANY_ATTEMPTS", "Muitas tentativas. Solicite um novo código.", status_code=429)

    if not user or not hmac.compare_digest(user.reset_token or "", body.codigo):
        return error_response("INVALID_CODE", "Código inválido", status_code=400)

    if not user.reset_token_expires or datetime.utcnow() > user.reset_token_expires:
        return error_response("EXPIRED_CODE", "Código expirado", status_code=400)

    user.senha_hash = hash_password(body.nova_senha)
    user.reset_token = None
    user.reset_token_expires = None
    await db.commit()
    await redis_client.delete(f"reset_attempts:{user.email}")

    return success_response({"message": "Senha redefinida com sucesso"})
