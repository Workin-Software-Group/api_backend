from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from typing import Optional
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.models import Usuario, Prestador, OrdemServico, Transacao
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
