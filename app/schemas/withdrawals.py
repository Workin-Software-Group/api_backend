from decimal import Decimal

from pydantic import BaseModel, Field
from typing import Optional


class WithdrawalCreate(BaseModel):
    # Decimal recusa NaN/Infinity, que passariam por todas as comparações de limite e saldo.
    valor: Decimal = Field(gt=0, max_digits=10, decimal_places=2)
    conta_bancaria_id: str


class WithdrawalResponse(BaseModel):
    id: str
    valor: float
    status: str
    solicitado_em: str
