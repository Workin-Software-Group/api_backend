from pydantic import BaseModel, EmailStr
from decimal import Decimal


class CreateOrderRequest(BaseModel):
    ordem_servico_id: str
    amount: Decimal
    description: str
    payer_email: EmailStr


class CreateOrderResponse(BaseModel):
    payment_id: str
    mp_order_id: str
    status: str