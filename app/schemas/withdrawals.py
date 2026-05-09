from pydantic import BaseModel
from typing import Optional


class WithdrawalCreate(BaseModel):
    valor: float
    conta_bancaria_id: str


class WithdrawalResponse(BaseModel):
    id: str
    valor: float
    status: str
    solicitado_em: str
