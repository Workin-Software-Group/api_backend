from pydantic import BaseModel, StringConstraints
from typing import Annotated, Optional, List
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


class EventCreate(BaseModel):
    inicio: datetime
    fim: datetime
    titulo: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    local: Annotated[str, StringConstraints(strip_whitespace=True, max_length=250)] | None = None
    descricao: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] | None = None
    dia_inteiro: bool = False


class BlockResponse(BaseModel):
    id: str
    inicio: datetime
    fim: datetime
    motivo: Optional[str]
