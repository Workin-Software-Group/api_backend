from pydantic import BaseModel
from typing import Optional
from decimal import Decimal


class ServiceCreate(BaseModel):
    titulo: str
    descricao: str
    preco_base: Decimal
    categoria_id: str


class ServiceUpdate(BaseModel):
    titulo: Optional[str] = None
    descricao: Optional[str] = None
    preco_base: Optional[Decimal] = None
    categoria_id: Optional[str] = None


class ServiceResponse(BaseModel):
    id: str
    titulo: str
    descricao: str
    preco_base: Decimal
    is_ativo: bool
    categoria_id: str
    prestador_id: str
