from pydantic import BaseModel
from typing import Optional


class ActivateUserRequest(BaseModel):
    is_ativo: bool


class AdminMetricsResponse(BaseModel):
    usuarios_ativos: int
    os_ultimo_mes: int
    volume_financeiro_mes: float
    taxa_conclusao: float
    disputas_abertas: int
    kyc_pendentes: int
