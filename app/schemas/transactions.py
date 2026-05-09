from pydantic import BaseModel
from enum import Enum


class GatewayEnum(str, Enum):
    STRIPE = "STRIPE"
    MERCADOPAGO = "MERCADOPAGO"
    PAGARME = "PAGARME"


class PaymentRequest(BaseModel):
    ordem_servico_id: str
    gateway: GatewayEnum
    payment_method: str


class TransactionResponse(BaseModel):
    id: str
    tipo: str
    valor_total: float
    status: str
    gateway: str
    criado_em: str
