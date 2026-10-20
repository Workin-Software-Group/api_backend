from pydantic import BaseModel, Field
from typing import Optional
from enum import Enum


class ResolucaoEnum(str, Enum):
    FAVOR_CLIENTE = "FAVOR_CLIENTE"
    FAVOR_PRESTADOR = "FAVOR_PRESTADOR"
    DIVIDIDO = "DIVIDIDO"


class DisputeCreate(BaseModel):
    ordem_servico_id: str
    motivo: str


class DestinoReembolsoEnum(str, Enum):
    GATEWAY = "GATEWAY"
    CARTEIRA = "CARTEIRA"


class DisputeResolve(BaseModel):
    resolucao: ResolucaoEnum
    percentual_cliente: Optional[float] = Field(None, ge=0, le=100)
    observacao: Optional[str] = None
    # Para onde vai a parte do cliente: estorno no meio de pagamento ou crédito na carteira Workin.
    destino_reembolso: DestinoReembolsoEnum = DestinoReembolsoEnum.GATEWAY


class DisputeResponse(BaseModel):
    id: str
    ordem_servico_id: str
    motivo: str
    status: str
    criado_em: str
