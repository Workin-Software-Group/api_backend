from pydantic import BaseModel
from typing import Optional
from enum import Enum


class TipoMidia(str, Enum):
    FOTO = "FOTO"
    VIDEO = "VIDEO"


class PortfolioCreate(BaseModel):
    tipo: TipoMidia
    url: str
    descricao: Optional[str] = None


class PortfolioResponse(BaseModel):
    id: str
    tipo: str
    url: str
    descricao: Optional[str]
    criado_em: str
