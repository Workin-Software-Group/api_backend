from pydantic import BaseModel, Field
from typing import Optional
from datetime import datetime


class UpdateUserRequest(BaseModel):
    cpf: Optional[str] = Field(default=None, pattern=r"^[0-9]{11}$")
    nome: Optional[str] = None
    telefone: Optional[str] = None
    foto_perfil: Optional[str] = None


class ChangePasswordRequest(BaseModel):
    senha_atual: str
    nova_senha: str


class DeleteAccountRequest(BaseModel):
    senha: str


class UsuarioResponse(BaseModel):
    id: str
    nome: str
    email: str
    telefone: Optional[str]
    tipo_usuario: str
    is_verificado: bool
    is_premium: bool = False
    is_ativo: bool
    foto_perfil: Optional[str]
    ultimo_login: Optional[datetime]
    criado_em: datetime


class UsuarioPublicoResponse(BaseModel):
    id: str
    nome: str
    foto_perfil: Optional[str]
    prestador: Optional[dict] = None
