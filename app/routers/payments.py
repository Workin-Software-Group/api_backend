import logging
import re

from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.dependencies import get_current_user, get_db, redis_client
from app.core.responses import error_response, kyc_pendente, success_response
from app.integrations.mercadopago.signature import is_valid_webhook_signature
from app.models.models import OrdemServico, Payment, PaymentStatus, Usuario, WebhookEvent
from app.schemas.payment import CreatePixRequest
from app.services import payment as payment_service

logger = logging.getLogger(__name__)

router = APIRouter()

# Id de order do Mercado Pago (ex.: ORD01HRYFWNYRE1MR1E60MW3X0T2P).
_ORDER_ID = re.compile(r"[A-Za-z0-9]{1,64}")

# Intervalo mínimo entre consultas ao gateway disparadas pelo app ao acompanhar o Pix.
_REFRESH_INTERVAL_SECONDS = 10


@router.post("/pix", status_code=201)
async def create_pix(
    data: CreatePixRequest,
    db: AsyncSession = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
):
    """Gera (ou devolve, se ainda válido) o Pix da OS. Chamadas repetidas não criam cobranças novas."""
    if bloqueio := kyc_pendente(current_user, "pagar"):
        return bloqueio
    order = await payment_service.lock_order(db, data.ordem_servico_id)
    if not order:
        return error_response("NOT_FOUND", "Ordem de serviço não encontrada", status_code=404)
    if order.cliente_id != current_user.id:
        return error_response("FORBIDDEN", "Apenas o cliente pode pagar", status_code=403)
    if order.status != "AGUARDANDO_PAGAMENTO":
        return error_response("INVALID_STATUS", "Ordem não aguarda pagamento", status_code=409)

    payment = await payment_service.create_or_reuse_pix(db, order, current_user)
    await db.commit()
    return success_response(payment_service.payment_to_dict(payment, order), status_code=201)


async def _load_owned_payment(db: AsyncSession, payment_id: str, user: Usuario):
    payment = (await db.execute(select(Payment).where(Payment.id == payment_id))).scalar_one_or_none()
    if not payment:
        return None, None, error_response("NOT_FOUND", "Pagamento não encontrado", status_code=404)
    order = (await db.execute(select(OrdemServico).where(OrdemServico.id == payment.order_id))).scalar_one_or_none()
    if not order or order.cliente_id != user.id:
        return None, None, error_response("FORBIDDEN", "Acesso negado", status_code=403)
    return payment, order, None


@router.get("/{payment_id}")
async def get_payment(
    payment_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
):
    """Status da cobrança para o app acompanhar o Pix. Enquanto pendente, reconsulta o gateway
    (no máximo a cada poucos segundos) para não depender só do webhook."""
    payment, order, error = await _load_owned_payment(db, payment_id, current_user)
    if error:
        return error

    if payment.status == PaymentStatus.PENDING and not payment_service.is_simulated(payment):
        if await redis_client.set(f"pix:refresh:{payment.id}", "1", ex=_REFRESH_INTERVAL_SECONDS, nx=True):
            order = await payment_service.lock_order(db, order.id)
            payment = await payment_service.lock_payment(db, payment.id)
            await payment_service.refresh_from_gateway(db, order, payment)
            await db.commit()

    return success_response(payment_service.payment_to_dict(payment, order))


@router.post("/{payment_id}/simulate-approval")
async def simulate_approval(
    payment_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: Usuario = Depends(get_current_user),
):
    """Somente desenvolvimento (PAYMENT_SIMULATION_ENABLED): aprova um Pix simulado."""
    if not settings.PAYMENT_SIMULATION_ENABLED:
        return error_response("NOT_FOUND", "Recurso não encontrado", status_code=404)
    payment, order, error = await _load_owned_payment(db, payment_id, current_user)
    if error:
        return error
    order = await payment_service.lock_order(db, order.id)
    payment = await payment_service.lock_payment(db, payment.id)
    await payment_service.simulate_approval(db, order, payment)
    await db.commit()
    return success_response(payment_service.payment_to_dict(payment, order))


@router.post("/webhook")
async def webhook(request: Request, db: AsyncSession = Depends(get_db)):
    """Notificações do Mercado Pago. Só valida, registra e enfileira: o processamento consulta
    a API do gateway no worker, então o corpo da notificação nunca é usado como verdade."""
    params = request.query_params
    data_id = params.get("data.id") or params.get("id") or ""
    topico = params.get("type") or params.get("topic") or ""
    x_request_id = request.headers.get("x-request-id", "")
    x_signature = request.headers.get("x-signature", "")

    if not is_valid_webhook_signature(x_signature, x_request_id, data_id):
        logger.warning("Webhook Mercado Pago com assinatura inválida (topico=%s)", topico)
        return error_response("INVALID_SIGNATURE", "Assinatura inválida", status_code=401)

    if topico != "order" or not _ORDER_ID.fullmatch(data_id):
        return success_response({"received": True, "ignored": True})

    try:
        body = await request.json()
    except ValueError:
        body = None

    inserted = await db.scalar(
        pg_insert(WebhookEvent)
        .values(
            provedor="MERCADOPAGO",
            request_id=x_request_id or f"sem-request-id:{data_id}:{x_signature}"[:120],
            topico=topico,
            recurso_id=data_id,
            payload={"action": body.get("action"), "type": body.get("type")} if isinstance(body, dict) else None,
        )
        .on_conflict_do_nothing(constraint="uq_webhook_events_provedor_request")
        .returning(WebhookEvent.id)
    )
    if inserted is None:
        return success_response({"received": True, "duplicate": True})

    from app.worker.tasks import process_mercadopago_order

    try:
        await run_in_threadpool(process_mercadopago_order.delay, data_id)
    except Exception:
        # Sem fila não confirmamos: o rollback apaga o evento e o Mercado Pago reenvia.
        logger.exception("Falha ao enfileirar notificação do pagamento %s", data_id)
        await db.rollback()
        return error_response("QUEUE_UNAVAILABLE", "Tente novamente", status_code=503)

    await db.commit()
    return success_response({"received": True})
