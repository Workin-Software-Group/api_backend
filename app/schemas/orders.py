from pydantic import BaseModel
from typing import Optional
from datetime import datetime


class ScheduleOrderRequest(BaseModel):
    data_agendada: datetime


class CancelOrderRequest(BaseModel):
    motivo: str


class OrderResponse(BaseModel):
    id: str
    codigo_os: Optional[str]
    status: str
    valor_final: Optional[float]
    data_agendada: Optional[datetime]
    cliente_id: str
    prestador_id: str
    criado_em: datetime
