# app/integrations/mercadopago/client.py
"""Wrapper síncrono da API de Pagamentos do Mercado Pago (/v1/payments).

O SDK é bloqueante: chame pelo `run_in_threadpool` dentro de rotas async.
Nunca logue payload completo: ele traz dados do pagador e o código Pix.
"""
import logging
from typing import Optional

import mercadopago
from mercadopago.config import RequestOptions

from app.core.config import settings

logger = logging.getLogger(__name__)


class MercadoPagoError(Exception):
    def __init__(self, message: str, status: Optional[int] = None):
        super().__init__(message)
        self.status = status

    @property
    def retryable(self) -> bool:
        # Sem status = falha de rede/timeout; 429 e 5xx são temporários.
        return self.status is None or self.status == 429 or self.status >= 500


class MercadoPagoClient:
    def __init__(self):
        self._sdk_instance = None

    @property
    def _sdk(self):
        # Criado sob demanda: o token pode não existir em dev/testes.
        if self._sdk_instance is None:
            if not settings.MERCADOPAGO_ACCESS_TOKEN:
                raise MercadoPagoError("Mercado Pago não configurado (MERCADOPAGO_ACCESS_TOKEN)", status=503)
            self._sdk_instance = mercadopago.SDK(settings.MERCADOPAGO_ACCESS_TOKEN)
        return self._sdk_instance

    @staticmethod
    def _options(idempotency_key: Optional[str] = None) -> RequestOptions:
        options = RequestOptions(connection_timeout=20.0)
        if idempotency_key:
            options.custom_headers = {"x-idempotency-key": idempotency_key}
        return options

    @staticmethod
    def _unwrap(result: dict, operacao: str) -> dict:
        status = result.get("status")
        response = result.get("response") or {}
        if status is None or status >= 400:
            message = response.get("message") if isinstance(response, dict) else None
            logger.warning("Mercado Pago %s falhou: status=%s mensagem=%s", operacao, status, message)
            raise MercadoPagoError(f"Mercado Pago {operacao}: {message or 'erro'}", status=status)
        return response

    def _call(self, operacao: str, fn, *args) -> dict:
        try:
            result = fn(*args)
        except MercadoPagoError:
            raise
        except Exception as e:  # rede, timeout, JSON inválido
            logger.warning("Mercado Pago %s sem resposta: %s", operacao, type(e).__name__)
            raise MercadoPagoError(f"Mercado Pago {operacao}: sem resposta do gateway") from e
        return self._unwrap(result, operacao)

    def create_payment(self, payment_data: dict, idempotency_key: str) -> dict:
        return self._call(
            "criar pagamento", self._sdk.payment().create, payment_data, self._options(idempotency_key)
        )

    def get_payment(self, payment_id: str) -> dict:
        return self._call("consultar pagamento", self._sdk.payment().get, payment_id)

    def cancel_payment(self, payment_id: str) -> dict:
        return self._call(
            "cancelar pagamento", self._sdk.payment().update, payment_id, {"status": "cancelled"}, self._options()
        )

    def refund_payment(self, payment_id: str, amount: Optional[str], idempotency_key: str) -> dict:
        """Sem `amount` o estorno é total."""
        body = {"amount": float(amount)} if amount is not None else None
        return self._call(
            "estornar pagamento", self._sdk.refund().create, payment_id, body, self._options(idempotency_key)
        )


mp_client = MercadoPagoClient()
