from pydantic import BaseModel, EmailStr, Field
from typing import Optional
from enum import Enum


class TipoUsuario(str, Enum):
    CLIENTE = "CLIENTE"
    PRESTADOR = "PRESTADOR"
    AMBOS = "AMBOS"


class RegisterRequest(BaseModel):
    nome: str
    email: EmailStr
    telefone: Optional[str] = None
    senha: str = Field(min_length=8, max_length=128)
    tipo_usuario: TipoUsuario


class LoginRequest(BaseModel):
    email: EmailStr
    senha: str = Field(min_length=8, max_length=128)


class RefreshRequest(BaseModel):
    refresh_token: str


class LogoutRequest(BaseModel):
    refresh_token: str


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class VerifyCodeRequest(BaseModel):
    email: EmailStr
    codigo: str = Field(pattern=r"^\d{6}$")


class ResetPasswordRequest(BaseModel):
    email: EmailStr
    codigo: str = Field(pattern=r"^\d{6}$")
    nova_senha: str = Field(min_length=8, max_length=128)


class GoogleLoginRequest(BaseModel):
    id_token: str


class GoogleRegisterRequest(BaseModel):
    id_token: str
    tipo_usuario: TipoUsuario
    telefone: Optional[str] = None


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str


class UsuarioBasico(BaseModel):
    id: str
    nome: str
    email: str
    tipo_usuario: str
    foto_perfil: Optional[str]


class LoginResponse(BaseModel):
    access_token: str
    refresh_token: str
    usuario: UsuarioBasico
