# app/integrations/mercadopago/client.py
import uuid
from typing import Optional
import mercadopago
from mercadopago.config import RequestOptions
from app.core.config import settings

class MercadoPagoClient:
    def __init__(self):
        self._sdk = mercadopago.SDK(settings.MERCADOPAGO_ACCESS_TOKEN)

    def create_order(self, order_data: dict, idempotency_key: str) -> dict:
        request_options = RequestOptions()
        request_options.custom_headers = {
            "x-idempotency-key": idempotency_key
        }
        result = self._sdk.order().create(order_data, request_options)

        print("MP STATUS:", result.get("status"))
        print("MP RESPONSE:", result.get("response"))

        if result.get("status", 500) >= 400:
            raise ValueError(f"Erro do Mercado Pago: {result.get('response')}")

        return result["response"]

    def get_payment(self, payment_id: str) -> dict:
        result = self._sdk.payment().get(payment_id)
        return result["response"]

    def get_order(self, order_id: str) -> dict:
        result = self._sdk.order().get(order_id)
        if result.get("status", 500) >= 400:
            raise ValueError(f"Erro do Mercado Pago: {result.get('response')}")
        return result["response"]

    def refund_order(self, order_id: str, refund_object: Optional[dict] = None) -> dict:
        """Sem refund_object o reembolso é total; com ele, parcial por transação."""
        request_options = RequestOptions()
        request_options.custom_headers = {"x-idempotency-key": str(uuid.uuid4())}
        result = self._sdk.order().refund(order_id, refund_object, request_options)
        if result.get("status", 500) >= 400:
            raise ValueError(f"Erro do Mercado Pago: {result.get('response')}")
        return result["response"]


mp_client = MercadoPagoClient()