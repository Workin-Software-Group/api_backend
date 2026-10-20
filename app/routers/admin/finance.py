from typing import Optional

from fastapi import APIRouter, Depends, Query
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.dependencies import get_current_admin
from app.core.responses import error_response, success_response
from app.integrations.mercadopago.client import mp_client
from app.models.models import (
    Carteira,
    MovimentoCarteira,
    OrdemServico,
    Payment,
    PaymentStatus,
    Transacao,
    Usuario,
)
from app.schemas.admin import AjusteTipoEnum, WalletAdjustmentRequest
from app.services import escrow
from app.services.admin import iso, log_admin_action, money, notify, paginate
from app.services.order_lifecycle import confirm_order_payment
from app.services.payment import PaymentService

router = APIRouter()


def _tx_dict(t: Transacao) -> dict:
    return {
        "id": t.id,
        "ordem_servico_id": t.ordem_servico_id,
        "tipo": t.tipo,
        "gateway": t.gateway,
        "gateway_transaction_id": t.gateway_transaction_id,
        "valor_total": money(t.valor_total),
        "valor_plataforma": money(t.valor_plataforma),
        "valor_prestador": money(t.valor_prestador),
        "status": t.status,
        "criado_em": iso(t.criado_em),
    }


def _payment_dict(p: Payment, with_payload: bool = False) -> dict:
    data = {
        "id": p.id,
        "order_id": p.order_id,
        "mp_order_id": p.mp_order_id,
        "status": p.status.value if p.status else None,
        "amount": money(p.amount),
        "created_at": iso(p.created_at),
        "updated_at": iso(p.updated_at),
    }
    if with_payload:
        data["raw_webhook_payload"] = p.raw_webhook_payload
    return data


def _mov_dict(m: MovimentoCarteira) -> dict:
    return {
        "id": m.id,
        "tipo": m.tipo,
        "valor": money(m.valor),
        "saldo_apos": money(m.saldo_apos),
        "descricao": m.descricao,
        "criado_em": iso(m.criado_em),
    }


# --- Transações ---

@router.get("/transactions")
async def list_all_transactions(
    tipo: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    ordem_servico_id: Optional[str] = Query(None),
    limit: int = Query(20, le=100),
    cursor: Optional[str] = Query(None),
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    query = select(Transacao)
    if tipo:
        query = query.where(Transacao.tipo == tipo)
    if status:
        query = query.where(Transacao.status == status)
    if ordem_servico_id:
        query = query.where(Transacao.ordem_servico_id == ordem_servico_id)
    page, meta = await paginate(db, query, Transacao.criado_em, limit, cursor)
    return success_response([_tx_dict(t) for t in page], meta=meta)


@router.get("/transactions/{transaction_id}")
async def get_transaction(
    transaction_id: str,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    tx = (await db.execute(select(Transacao).where(Transacao.id == transaction_id))).scalar_one_or_none()
    if not tx:
        return error_response("NOT_FOUND", "Transação não encontrada", status_code=404)

    order = (await db.execute(select(OrdemServico).where(OrdemServico.id == tx.ordem_servico_id))).scalar_one_or_none()
    data = _tx_dict(tx)
    data["ordem_servico"] = (
        {"id": order.id, "codigo_os": order.codigo_os, "status": order.status, "cliente_id": order.cliente_id,
         "prestador_id": order.prestador_id}
        if order
        else None
    )
    return success_response(data)


# --- Pagamentos Mercado Pago ---

@router.get("/payments")
async def list_payments(
    status: Optional[PaymentStatus] = Query(None),
    order_id: Optional[str] = Query(None),
    limit: int = Query(20, le=100),
    cursor: Optional[str] = Query(None),
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    query = select(Payment)
    if status:
        query = query.where(Payment.status == status)
    if order_id:
        query = query.where(Payment.order_id == order_id)
    page, meta = await paginate(db, query, Payment.created_at, limit, cursor)
    return success_response([_payment_dict(p) for p in page], meta=meta)


@router.get("/payments/{payment_id}")
async def get_payment(
    payment_id: str,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    payment = (await db.execute(select(Payment).where(Payment.id == payment_id))).scalar_one_or_none()
    if not payment:
        return error_response("NOT_FOUND", "Pagamento não encontrado", status_code=404)
    return success_response(_payment_dict(payment, with_payload=True))


@router.post("/payments/{payment_id}/sync")
async def sync_payment(
    payment_id: str,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Reconsulta o pedido no Mercado Pago, para quando o webhook se perdeu."""
    payment = (
        await db.execute(select(Payment).where(Payment.id == payment_id).with_for_update())
    ).scalar_one_or_none()
    if not payment:
        return error_response("NOT_FOUND", "Pagamento não encontrado", status_code=404)
    if not payment.mp_order_id:
        return error_response("NO_GATEWAY_ID", "Pagamento sem ID do Mercado Pago", status_code=400)
    if not settings.MERCADOPAGO_ACCESS_TOKEN:
        return error_response("GATEWAY_NOT_CONFIGURED", "Mercado Pago não configurado", status_code=503)

    try:
        mp_order = await run_in_threadpool(mp_client.get_order, payment.mp_order_id)
    except ValueError as e:
        return error_response("GATEWAY_ERROR", str(e), status_code=502)

    # Orders API: status do pedido em "status"; pagamentos individuais em transactions.payments[].status.
    mp_payments = (mp_order.get("transactions") or {}).get("payments") or []
    mp_status = (mp_payments[0].get("status") if mp_payments else None) or mp_order.get("status")
    status_map = {
        "processed": "approved",
        "accredited": "approved",
        "approved": "approved",
        "refunded": "refunded",
        "canceled": "cancelled",
        "cancelled": "cancelled",
        "rejected": "rejected",
        "failed": "rejected",
    }
    novo_status = PaymentService._map_status(status_map.get(mp_status, mp_status or ""))

    antes = payment.status.value if payment.status else None
    pagamento_confirmado = False
    if payment.status != novo_status:
        payment.status = novo_status
        if novo_status == PaymentStatus.APPROVED:
            order = (
                await db.execute(select(OrdemServico).where(OrdemServico.id == payment.order_id))
            ).scalar_one_or_none()
            if order:
                await confirm_order_payment(db, order)
                pagamento_confirmado = True

    log_admin_action(db, admin, "payment", payment.id, "ADMIN_PAGAMENTO_SINCRONIZADO", None,
                     {"status": antes}, {"status": novo_status.value}, {"mp_status": mp_status})
    await db.commit()
    return success_response(
        {
            **_payment_dict(payment),
            "status_anterior": antes,
            "status_mercadopago": mp_status,
            "pagamento_confirmado_na_os": pagamento_confirmado,
        }
    )


# --- Carteiras ---

@router.get("/wallets/{usuario_id}")
async def get_wallet(
    usuario_id: str,
    limit: int = Query(20, le=100),
    cursor: Optional[str] = Query(None),
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    wallet = (await db.execute(select(Carteira).where(Carteira.usuario_id == usuario_id))).scalar_one_or_none()
    if not wallet:
        return error_response("NOT_FOUND", "Carteira não encontrada", status_code=404)

    query = select(MovimentoCarteira).where(MovimentoCarteira.carteira_id == wallet.id)
    page, meta = await paginate(db, query, MovimentoCarteira.criado_em, limit, cursor)
    return success_response(
        {
            "id": wallet.id,
            "usuario_id": wallet.usuario_id,
            "saldo": money(wallet.saldo) or 0,
            "saldo_bloqueado": money(wallet.saldo_bloqueado) or 0,
            "movimentos": [_mov_dict(m) for m in page],
        },
        meta=meta,
    )


@router.post("/wallets/{usuario_id}/adjustments", status_code=201)
async def adjust_wallet(
    usuario_id: str,
    body: WalletAdjustmentRequest,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    user = (await db.execute(select(Usuario).where(Usuario.id == usuario_id))).scalar_one_or_none()
    if not user:
        return error_response("NOT_FOUND", "Usuário não encontrado", status_code=404)

    wallet = await escrow.get_or_create_wallet(db, usuario_id)
    valor = escrow.to_money(body.valor)
    saldo_antes = escrow.to_money(wallet.saldo)
    if body.tipo == AjusteTipoEnum.DEBITO:
        if saldo_antes < valor:
            return error_response("INSUFFICIENT_BALANCE", "Saldo insuficiente para o débito", status_code=400)
        valor = -valor

    novo_saldo = escrow.add_wallet_movement(db, wallet, f"AJUSTE_ADMIN_{body.tipo.value}", valor, body.motivo)
    log_admin_action(db, admin, "carteira", wallet.id, "ADMIN_CARTEIRA_AJUSTADA", body.motivo,
                     {"saldo": saldo_antes}, {"saldo": novo_saldo}, {"valor": valor, "usuario_id": usuario_id})
    notify(
        db, usuario_id,
        "Crédito na sua carteira" if valor > 0 else "Débito na sua carteira",
        f"R$ {abs(valor):.2f} - {body.motivo}", "carteira", wallet.id,
    )
    await db.commit()
    return success_response(
        {"carteira_id": wallet.id, "valor": float(valor), "saldo": float(novo_saldo)},
        status_code=201,
    )
