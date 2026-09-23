import uuid

import stripe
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
from app.services.order_lifecycle import confirm_order_payment

router = APIRouter()
stripe.api_key = settings.STRIPE_SECRET_KEY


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


async def _hold_provider_funds(
    db: AsyncSession,
    order: OrdemServico,
    amount: float,
) -> None:
    provider_result = await db.execute(
        select(Prestador).where(Prestador.id == order.prestador_id)
    )
    provider = provider_result.scalar_one_or_none()
    if provider is None:
        return

    wallet_result = await db.execute(
        select(Carteira).where(Carteira.usuario_id == provider.usuario_id)
    )
    wallet = wallet_result.scalar_one_or_none()
    if wallet:
        wallet.saldo_bloqueado = float(wallet.saldo_bloqueado or 0) + amount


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
    valor_centavos = int(valor * 100)
    valor_plataforma = valor * settings.PLATFORM_FEE_PERCENT / 100
    valor_prestador = valor - valor_plataforma

    if settings.PAYMENT_SIMULATION_ENABLED:
        gateway_transaction_id = f"sim-{uuid.uuid4()}"
        client_secret = None
        transaction_status = "RETIDO"
    else:
        try:
            intent = stripe.PaymentIntent.create(
                amount=valor_centavos,
                currency="brl",
                automatic_payment_methods={"enabled": True},
                metadata={
                    "ordem_servico_id": str(order.id),
                    "user_id": str(current_user.id),
                },
            )
        except stripe.StripeError as e:
            return error_response("PAYMENT_ERROR", str(e), status_code=400)
        gateway_transaction_id = intent.id
        client_secret = intent.client_secret
        transaction_status = "PENDENTE"

    transacao = Transacao(
        ordem_servico_id=order.id,
        tipo="PAGAMENTO",
        gateway=body.gateway.value if settings.PAYMENT_SIMULATION_ENABLED else "STRIPE",
        gateway_transaction_id=gateway_transaction_id,
        valor_total=valor,
        valor_plataforma=valor_plataforma,
        valor_prestador=valor_prestador,
        status=transaction_status,
    )
    db.add(transacao)

    if settings.PAYMENT_SIMULATION_ENABLED:
        await _hold_provider_funds(db, order, valor_prestador)
        await confirm_order_payment(db, order)

    await db.commit()
    await db.refresh(transacao)

    data = _tx_to_dict(transacao)
    data["client_secret"] = client_secret
    return success_response(data, status_code=201)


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
    sig = request.headers.get("stripe-signature", "")

    try:
        event = stripe.Webhook.construct_event(
            body_bytes, sig, settings.STRIPE_WEBHOOK_SECRET
        )
    except stripe.errors.SignatureVerificationError:
        return error_response("INVALID_SIGNATURE", "Assinatura inválida", status_code=401)
    except Exception:
        return error_response("INVALID_PAYLOAD", "Payload inválido", status_code=400)

    status_map = {
        "payment_intent.succeeded": "RETIDO",
        "payment_intent.payment_failed": "FALHOU",
        "charge.refunded": "REEMBOLSADO",
    }
    new_status = status_map.get(event["type"])

    if new_status:
        gateway_tx_id = event["data"]["object"]["id"]
        result = await db.execute(
            select(Transacao).where(Transacao.gateway_transaction_id == gateway_tx_id)
        )
        tx = result.scalar_one_or_none()
        if tx:
            was_held = tx.status == "RETIDO"
            tx.status = new_status
            if event["type"] == "payment_intent.succeeded":
                order_result = await db.execute(
                    select(OrdemServico).where(OrdemServico.id == tx.ordem_servico_id)
                )
                order = order_result.scalar_one_or_none()
                if order:
                    if not was_held:
                        await _hold_provider_funds(
                            db,
                            order,
                            float(tx.valor_prestador or 0),
                        )
                    await confirm_order_payment(db, order)
            await db.commit()

    return success_response({"received": True})
