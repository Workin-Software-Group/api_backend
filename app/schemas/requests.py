from datetime import date, time
from pydantic import BaseModel
from typing import List, Optional
from enum import Enum


class Urgencia(str, Enum):
    BAIXA = "BAIXA"
    MEDIA = "MEDIA"
    ALTA = "ALTA"


class RequestStatusEnum(str, Enum):
    ABERTA = "ABERTA"
    EM_NEGOCIACAO = "EM_NEGOCIACAO"
    FECHADA = "FECHADA"
    CANCELADA = "CANCELADA"


class RequestCreate(BaseModel):
    titulo: str
    descricao: str
    categoria_id: str
    endereco_id: str
    urgencia: Urgencia
    prestador_id: Optional[str] = None
    fotos: List[str] = []
    data_atendimento: date | None = None
    hora_atendimento: time | None = None

class RequestResponse(BaseModel):
    id: str
    titulo: str
    descricao: str
    urgencia: str
    status: str
    categoria_id: str
    endereco_id: str
    cliente_id: str
    criado_em: str
