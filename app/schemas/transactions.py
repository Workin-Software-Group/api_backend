from pydantic import BaseModel


class TransactionResponse(BaseModel):
    id: str
    tipo: str
    valor_total: float
    status: str
    gateway: str
    criado_em: str
