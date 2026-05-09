from pydantic import BaseModel
from typing import Optional


class WalletResponse(BaseModel):
    saldo: float
    saldo_bloqueado: float


class MovementResponse(BaseModel):
    tipo: str
    valor: float
    saldo_apos: float
    descricao: Optional[str]
    criado_em: str
