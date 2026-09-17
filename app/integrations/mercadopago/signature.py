import hmac
import hashlib
from app.core.config import settings
from fastapi import HTTPException

def validate_webhook_signature(x_signature: str, x_request_id: str, data_id: str):
    parts = dict(p.split("=") for p in x_signature.split(","))
    ts = parts.get("ts")
    hash_received = parts.get("v1")

    manifest = f"id:{data_id};request-id:{x_request_id};ts:{ts};"
    hash_calculated = hmac.new(
        settings.MERCADOPAGO_WEBHOOK_SECRET.encode(),
        manifest.encode(),
        hashlib.sha256,
    ).hexdigest()

    if not hmac.compare_digest(hash_calculated, hash_received):
        raise HTTPException(status_code=401, detail="Assinatura inválida")