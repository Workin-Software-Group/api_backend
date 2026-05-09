import hashlib
import hmac
from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from typing import Optional
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.core.config import settings
from app.models.models import Usuario, Prestador, OrdemServico, Transacao, Carteira, MovimentoCarteira
from app.schemas.transactions import PaymentRequest
from app.core.responses import success_response, error_response

router = APIRouter()


def _tx_to_dict(t: Transacao) -> dict:
    return {
        "id": t.id,
        "tipo": t.tipo,
        "gateway": t.gateway,
        "gateway_transaction_id": t.gateway_transaction_id,
        "valor_total": float(t.valor_total) if t.valor_total else None,
        "valor_plataforma": float(t.valor_plataforma) if t.valor_plataforma else None,
        "valor_prestador": float(t.valor_prestador) if t.valor_prestador else None,
        "status": t.status,
        "criado_em": t.criado_em.isoformat() if t.criado_em else None,
    }


@router.post("/pay")
async def pay_order(
    body: PaymentRequest,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    order_result = await db.execute(select(OrdemServico).where(OrdemServico.id == body.ordem_servico_id))
    order = order_result.scalar_one_or_none()
    if not order:
        return error_response("NOT_FOUND", "Ordem de serviço não encontrada", status_code=404)

    if order.cliente_id != current_user.id:
        return error_response("FORBIDDEN", "Apenas o cliente pode pagar", status_code=403)

    if order.status != "AGUARDANDO_PAGAMENTO":
        return error_response("INVALID_STATUS", "Ordem não aguarda pagamento", status_code=400)

    valor = float(order.valor_final or 0)
    valor_plataforma = valor * settings.PLATFORM_FEE_PERCENT / 100
    valor_prestador = valor - valor_plataforma

    # In production: call gateway API here
    # For now: create mock transaction
    transacao = Transacao(
        ordem_servico_id=order.id,
        tipo="PAGAMENTO",
        gateway=body.gateway.value,
        gateway_transaction_id=f"mock_{order.id[:8]}",
        valor_total=valor,
        valor_plataforma=valor_plataforma,
        valor_prestador=valor_prestador,
        status="RETIDO",
    )
    db.add(transacao)

    # Block amount in provider wallet
    pres_result = await db.execute(select(Prestador).where(Prestador.id == order.prestador_id))
    prestador = pres_result.scalar_one_or_none()
    if prestador:
        wallet_result = await db.execute(select(Carteira).where(Carteira.usuario_id == prestador.usuario_id))
        wallet = wallet_result.scalar_one_or_none()
        if wallet:
            wallet.saldo_bloqueado = float(wallet.saldo_bloqueado or 0) + valor_prestador

    await db.commit()
    await db.refresh(transacao)
    return success_response(_tx_to_dict(transacao), status_code=201)


@router.get("")
async def list_transactions(
    limit: int = Query(20, le=100),
    cursor: Optional[str] = Query(None),
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    pres_result = await db.execute(select(Prestador).where(Prestador.usuario_id == current_user.id))
    prestador = pres_result.scalar_one_or_none()

    if prestador:
        order_ids_q = select(OrdemServico.id).where(
            (OrdemServico.cliente_id == current_user.id) | (OrdemServico.prestador_id == prestador.id)
        )
    else:
        order_ids_q = select(OrdemServico.id).where(OrdemServico.cliente_id == current_user.id)

    query = select(Transacao).where(Transacao.ordem_servico_id.in_(order_ids_q))
    if cursor:
        query = query.where(Transacao.criado_em < cursor)
    query = query.order_by(Transacao.criado_em.desc()).limit(limit + 1)

    result = await db.execute(query)
    items = result.scalars().all()
    has_more = len(items) > limit
    page = items[:limit]
    next_cursor = page[-1].criado_em.isoformat() if has_more and page else None

    return success_response(
        [_tx_to_dict(t) for t in page],
        meta={"has_more": has_more, "next_cursor": next_cursor},
    )


@router.get("/{transaction_id}")
async def get_transaction(
    transaction_id: str,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Transacao).where(Transacao.id == transaction_id))
    tx = result.scalar_one_or_none()
    if not tx:
        return error_response("NOT_FOUND", "Transação não encontrada", status_code=404)

    # Verify access
    order_result = await db.execute(select(OrdemServico).where(OrdemServico.id == tx.ordem_servico_id))
    order = order_result.scalar_one_or_none()
    pres_result = await db.execute(select(Prestador).where(Prestador.usuario_id == current_user.id))
    prestador = pres_result.scalar_one_or_none()
    if not order or (
        order.cliente_id != current_user.id and not (prestador and order.prestador_id == prestador.id)
    ):
        return error_response("FORBIDDEN", "Acesso negado", status_code=403)

    return success_response(_tx_to_dict(tx))


@router.post("/webhook")
async def payment_webhook(request: Request, db: AsyncSession = Depends(get_db)):
    body_bytes = await request.body()

    # HMAC validation
    signature = request.headers.get("X-Webhook-Signature", "")
    if settings.PAYMENT_WEBHOOK_SECRET:
        expected = hmac.new(
            settings.PAYMENT_WEBHOOK_SECRET.encode(),
            body_bytes,
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest(signature, f"sha256={expected}"):
            return error_response("INVALID_SIGNATURE", "Assinatura inválida", status_code=401)

    try:
        import json
        payload = json.loads(body_bytes)
    except Exception:
        return error_response("INVALID_PAYLOAD", "Payload inválido", status_code=400)

    gateway_tx_id = payload.get("transaction_id") or payload.get("id")
    status_map = {
        "approved": "LIBERADO",
        "paid": "LIBERADO",
        "refunded": "REEMBOLSADO",
        "failed": "FALHOU",
        "cancelled": "FALHOU",
    }
    new_status = status_map.get(payload.get("status", ""), None)

    if gateway_tx_id and new_status:
        result = await db.execute(
            select(Transacao).where(Transacao.gateway_transaction_id == gateway_tx_id)
        )
        tx = result.scalar_one_or_none()
        if tx:
            tx.status = new_status
            await db.commit()

    return success_response({"received": True})
