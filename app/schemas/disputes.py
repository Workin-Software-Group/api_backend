from pydantic import BaseModel
from typing import Optional
from enum import Enum


class ResolucaoEnum(str, Enum):
    FAVOR_CLIENTE = "FAVOR_CLIENTE"
    FAVOR_PRESTADOR = "FAVOR_PRESTADOR"
    DIVIDIDO = "DIVIDIDO"


class DisputeCreate(BaseModel):
    ordem_servico_id: str
    motivo: str


class DisputeResolve(BaseModel):
    resolucao: ResolucaoEnum
    percentual_cliente: Optional[float] = None
    observacao: Optional[str] = None


class DisputeResponse(BaseModel):
    id: str
    ordem_servico_id: str
    motivo: str
    status: str
    criado_em: str
