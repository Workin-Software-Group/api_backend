from pydantic import BaseModel
from typing import Optional, List
from datetime import datetime


class AvailabilitySlot(BaseModel):
    dia_semana: int
    hora_inicio: str
    hora_fim: str


class AvailabilityUpdate(BaseModel):
    slots: List[AvailabilitySlot]


class BlockCreate(BaseModel):
    inicio: datetime
    fim: datetime
    motivo: Optional[str] = None


class BlockResponse(BaseModel):
    id: str
    inicio: datetime
    fim: datetime
    motivo: Optional[str]
