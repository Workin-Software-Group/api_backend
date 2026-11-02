# app/integrations/mercadopago/client.py
"""Cliente síncrono da API de Orders do Mercado Pago (/v1/orders).

Chamadas HTTP diretas (sem o SDK, cuja interface muda entre versões). É bloqueante:
dentro de rotas async, chame pelo `run_in_threadpool`.
Nunca logue o corpo das respostas: ele traz dados do pagador e o código Pix.
"""
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Optional

import httpx
from dateutil import parser as date_parser

from app.core.config import settings

logger = logging.getLogger(__name__)

API_URL = "https://api.mercadopago.com"
_TIMEOUT = httpx.Timeout(20.0, connect=10.0)
_TENTATIVAS = 3


class MercadoPagoError(Exception):
    def __init__(self, message: str, status: Optional[int] = None, code: Optional[str] = None):
        super().__init__(message)
        self.status = status
        self.code = code

    @property
    def retryable(self) -> bool:
        # Sem status = falha de rede/timeout; 423 (recurso travado), 429 e 5xx são temporários.
        return self.status is None or self.status in (423, 429) or self.status >= 500


def _money(value) -> Decimal:
    try:
        return Decimal(str(value or 0)).quantize(Decimal("0.01"))
    except InvalidOperation:
        return Decimal("0.00")


def _datetime(value: Optional[str]) -> Optional[datetime]:
    """Datas da API vêm com fuso; o banco guarda UTC sem fuso."""
    if not value:
        return None
    try:
        parsed = date_parser.isoparse(value)
    except (ValueError, TypeError):
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


@dataclass
class OrderState:
    """O que o backend usa de uma order: identidade, status, valores e dados do Pix."""
    order_id: str
    payment_id: Optional[str]           # transactions.payments[0].id (PAY...), usado no estorno parcial
    status: str                         # status da order: created, action_required, processed, canceled...
    status_detail: str
    external_reference: Optional[str]
    total_amount: Decimal
    refunded_amount: Decimal
    refund_ids: list
    qr_code: Optional[str] = None
    qr_code_base64: Optional[str] = None
    ticket_url: Optional[str] = None
    expires_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


def parse_order(order: dict) -> OrderState:
    transactions = order.get("transactions") or {}
    payments = transactions.get("payments") or []
    payment = payments[0] if payments else {}
    method = payment.get("payment_method") or {}
    refunds = [
        r for r in (transactions.get("refunds") or [])
        if (r.get("status") or "processed") not in ("failed", "canceled", "cancelled")
    ]
    return OrderState(
        order_id=str(order.get("id") or ""),
        payment_id=payment.get("id"),
        status=(order.get("status") or "").lower(),
        status_detail=(order.get("status_detail") or "").lower(),
        external_reference=order.get("external_reference"),
        total_amount=_money(order.get("total_amount")),
        refunded_amount=sum((_money(r.get("amount")) for r in refunds), Decimal("0.00")),
        refund_ids=[r.get("id") for r in refunds if r.get("id")],
        qr_code=method.get("qr_code"),
        qr_code_base64=method.get("qr_code_base64"),
        ticket_url=method.get("ticket_url"),
        expires_at=_datetime(payment.get("date_of_expiration") or order.get("date_of_expiration")),
        updated_at=_datetime(order.get("last_updated_date")),
    )


class MercadoPagoClient:
    def _request(self, operacao: str, method: str, path: str,
                 idempotency_key: Optional[str] = None, body: Optional[dict] = None,
                 params: Optional[dict] = None) -> dict:
        if not settings.MERCADOPAGO_ACCESS_TOKEN:
            raise MercadoPagoError("Mercado Pago não configurado (MERCADOPAGO_ACCESS_TOKEN)", status=503)
        headers = {"Authorization": f"Bearer {settings.MERCADOPAGO_ACCESS_TOKEN}"}
        if idempotency_key:
            # Mesma chave em todas as tentativas: o gateway nunca executa a operação duas vezes
            # (a repetição pode voltar 409 idempotency_key_already_used; quem chama trata).
            headers["X-Idempotency-Key"] = idempotency_key

        erro: Optional[MercadoPagoError] = None
        for tentativa in range(_TENTATIVAS):
            if tentativa:
                time.sleep(0.5 * 2 ** (tentativa - 1))
            try:
                resp = httpx.request(
                    method, API_URL + path, headers=headers, json=body, params=params, timeout=_TIMEOUT
                )
            except httpx.HTTPError as e:
                logger.warning("Mercado Pago %s sem resposta: %s", operacao, type(e).__name__)
                erro = MercadoPagoError(f"Mercado Pago {operacao}: sem resposta do gateway")
                continue
            if resp.status_code < 400:
                return resp.json() if resp.content else {}
            erro = self._error(operacao, resp)
            if not erro.retryable:
                break
        raise erro

    @staticmethod
    def _error(operacao: str, resp: httpx.Response) -> MercadoPagoError:
        code = message = None
        try:
            data = resp.json()
            first = (data.get("errors") or [{}])[0] if isinstance(data, dict) else {}
            code = first.get("code") or data.get("code") or data.get("error")
            message = first.get("message") or data.get("message")
        except ValueError:
            pass
        logger.warning("Mercado Pago %s falhou: status=%s code=%s", operacao, resp.status_code, code)
        return MercadoPagoError(f"Mercado Pago {operacao}: {message or code or 'erro'}", resp.status_code, code)

    def create_order(self, order_data: dict, idempotency_key: str) -> dict:
        return self._request("criar order", "POST", "/v1/orders", idempotency_key, order_data)

    def get_order(self, order_id: str) -> dict:
        return self._request("consultar order", "GET", f"/v1/orders/{order_id}")

    def find_order_by_reference(self, external_reference: str) -> Optional[dict]:
        """Order com essa referência externa, ou None. Usada quando a chave de idempotência já foi
        consumida (409) e a order criada antes precisa ser recuperada."""
        result = self._request("buscar order", "GET", "/v1/orders", params={"external_reference": external_reference})
        items = result.get("data") or result.get("results") or result.get("elements") or []
        for item in items:
            if item.get("external_reference") == external_reference and item.get("id"):
                return self.get_order(item["id"])
        return None

    def cancel_order(self, order_id: str, idempotency_key: str) -> dict:
        return self._request("cancelar order", "POST", f"/v1/orders/{order_id}/cancel", idempotency_key)

    def refund_order(self, order_id: str, idempotency_key: str,
                     payment_id: Optional[str] = None, amount: Optional[str] = None) -> dict:
        """Sem `amount` o estorno é total (corpo vazio); com ele, parcial sobre o pagamento `payment_id`."""
        body = {"transactions": [{"id": payment_id, "amount": amount}]} if amount is not None else None
        return self._request("estornar order", "POST", f"/v1/orders/{order_id}/refund", idempotency_key, body)


mp_client = MercadoPagoClient()
