import hashlib
import hmac
import time
from typing import Optional

from app.core.config import settings


def _parse_signature(x_signature: str) -> dict:
    parts = {}
    for item in (x_signature or "").split(","):
        key, sep, value = item.strip().partition("=")
        if sep:
            parts[key.strip()] = value.strip()
    return parts


def is_valid_webhook_signature(
    x_signature: str,
    x_request_id: str,
    data_id: str,
    now: Optional[float] = None,
) -> bool:
    """Valida o header x-signature do Mercado Pago (HMAC-SHA256 sobre o manifest oficial).

    `data_id` vem da query string (`data.id`). Rejeita assinaturas fora da janela de tempo
    para limitar replay de notificações capturadas.
    """
    secret = settings.MERCADOPAGO_WEBHOOK_SECRET
    if not secret or not x_signature or not data_id:
        return False

    parts = _parse_signature(x_signature)
    ts, received = parts.get("ts"), parts.get("v1")
    if not ts or not received or not ts.isdigit():
        return False

    ts_seconds = int(ts) / 1000 if len(ts) > 11 else int(ts)  # aceita segundos ou milissegundos
    current = time.time() if now is None else now
    if abs(current - ts_seconds) > settings.MERCADOPAGO_WEBHOOK_TOLERANCE_SECONDS:
        return False

    # A documentação pede o id em minúsculas quando é alfanumérico.
    manifest = f"id:{data_id.lower()};"
    if x_request_id:
        manifest += f"request-id:{x_request_id};"
    manifest += f"ts:{ts};"
    expected = hmac.new(secret.encode(), manifest.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, received)
