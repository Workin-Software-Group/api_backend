from enum import Enum
from typing import Optional
from pydantic import BaseModel, Field


class ReportReason(str, Enum):
    PERFIL_FALSO = "PERFIL_FALSO"
    CONTEUDO_INADEQUADO = "CONTEUDO_INADEQUADO"
    GOLPE = "GOLPE"
    COMPORTAMENTO_ABUSIVO = "COMPORTAMENTO_ABUSIVO"
    OUTRO = "OUTRO"


class ReportCreate(BaseModel):
    prestador_id: str
    motivo: ReportReason
    descricao: Optional[str] = Field(None, max_length=1000)
