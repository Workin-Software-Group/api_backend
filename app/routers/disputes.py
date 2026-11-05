from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from typing import Optional
from datetime import datetime, timezone
from decimal import Decimal
from app.core.database import get_db
from app.core.dependencies import get_current_user, get_current_admin
from app.models.models import Usuario, Prestador, OrdemServico, Disputa
from app.schemas.disputes import DisputeCreate, DisputeResolve
from app.core.responses import success_response, error_response
from app.services import escrow
from app.services.admin import log_admin_action
from app.services.notifications import notify, prestador_usuario_id

router = APIRouter()


def _disputa_to_dict(d: Disputa) -> dict:
    return {
        "id": d.id,
        "ordem_servico_id": d.ordem_servico_id,
        "aberto_por": d.aberto_por,
        "motivo": d.motivo,
        "status": d.status,
        "resolucao": d.resolucao,
        "percentual_cliente": float(d.percentual_cliente) if d.percentual_cliente else None,
        "observacao": d.observacao,
        "responsavel_id": d.responsavel_id,
        "criado_em": d.criado_em.isoformat() if d.criado_em else None,
        "resolvido_em": d.resolvido_em.isoformat() if d.resolvido_em else None,
    }


@router.post("", status_code=201)
async def create_dispute(
    body: DisputeCreate,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Trava a OS: sem isso, a disputa e a liberação do pagamento podem acontecer juntas.
    order_result = await db.execute(
        select(OrdemServico).where(OrdemServico.id == body.ordem_servico_id).with_for_update()
    )
    order = order_result.scalar_one_or_none()
    if not order:
        return error_response("NOT_FOUND", "Ordem de serviço não encontrada", status_code=404)

    pres_result = await db.execute(select(Prestador).where(Prestador.usuario_id == current_user.id))
    prestador = pres_result.scalar_one_or_none()

    is_client = order.cliente_id == current_user.id
    is_provider = prestador and order.prestador_id == prestador.id

    if not is_client and not is_provider:
        return error_response("FORBIDDEN", "Acesso negado", status_code=403)

    if order.status not in ("EM_ANDAMENTO", "CONCLUIDO"):
        return error_response("INVALID_STATUS", "Disputa só pode ser aberta em ordens em andamento ou concluídas", status_code=400)

    # Check for existing open dispute
    existing = await db.execute(
        select(Disputa).where(
            Disputa.ordem_servico_id == body.ordem_servico_id,
            Disputa.status.in_(["ABERTA", "EM_ANALISE"]),
        )
    )
    if existing.scalar_one_or_none():
        return error_response("DISPUTE_EXISTS", "Já existe uma disputa aberta para esta ordem", status_code=409)

    disputa = Disputa(
        ordem_servico_id=body.ordem_servico_id,
        aberto_por=current_user.id,
        motivo=body.motivo,
        status="ABERTA",
    )
    db.add(disputa)
    order.status = "EM_DISPUTA"
    await db.flush()  # gera disputa.id para a notificação
    destinatario = await prestador_usuario_id(db, order.prestador_id) if is_client else order.cliente_id
    notify(
        db, destinatario, "DISPUTA_ABERTA", "Disputa aberta",
        f"Foi aberta uma disputa na {order.codigo_os}. A equipe Workin vai analisar o caso.",
        "disputa", disputa.id,
    )
    await db.commit()
    await db.refresh(disputa)
    return success_response(_disputa_to_dict(disputa), status_code=201)


@router.get("")
async def list_disputes(
    status: Optional[str] = Query(None),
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

    query = select(Disputa).where(Disputa.ordem_servico_id.in_(order_ids_q))
    if status:
        query = query.where(Disputa.status == status)
    if cursor:
        query = query.where(Disputa.criado_em < cursor)
    query = query.order_by(Disputa.criado_em.desc()).limit(limit + 1)

    result = await db.execute(query)
    items = result.scalars().all()
    has_more = len(items) > limit
    page = items[:limit]
    next_cursor = page[-1].criado_em.isoformat() if has_more and page else None

    return success_response(
        [_disputa_to_dict(d) for d in page],
        meta={"has_more": has_more, "next_cursor": next_cursor},
    )


@router.get("/{dispute_id}")
async def get_dispute(
    dispute_id: str,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Disputa).where(Disputa.id == dispute_id))
    disputa = result.scalar_one_or_none()
    if not disputa:
        return error_response("NOT_FOUND", "Disputa não encontrada", status_code=404)

    order_result = await db.execute(select(OrdemServico).where(OrdemServico.id == disputa.ordem_servico_id))
    order = order_result.scalar_one_or_none()
    pres_result = await db.execute(select(Prestador).where(Prestador.usuario_id == current_user.id))
    prestador = pres_result.scalar_one_or_none()

    if order.cliente_id != current_user.id and not (prestador and order.prestador_id == prestador.id):
        return error_response("FORBIDDEN", "Acesso negado", status_code=403)

    return success_response(_disputa_to_dict(disputa))


@router.patch("/{dispute_id}/resolve")
async def resolve_dispute(
    dispute_id: str,
    body: DisputeResolve,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Disputa).where(Disputa.id == dispute_id).with_for_update())
    disputa = result.scalar_one_or_none()
    if not disputa:
        return error_response("NOT_FOUND", "Disputa não encontrada", status_code=404)

    if disputa.status == "FINALIZADA":
        return error_response("ALREADY_RESOLVED", "Disputa já foi resolvida", status_code=400)

    if body.resolucao.value == "DIVIDIDO" and body.percentual_cliente is None:
        return error_response(
            "MISSING_PERCENT",
            "Percentual do cliente é obrigatório para resolução dividida",
            field="percentual_cliente",
            status_code=400,
        )

    percentual_cliente = {
        "FAVOR_CLIENTE": Decimal("100"),
        "FAVOR_PRESTADOR": Decimal("0"),
    }.get(body.resolucao.value, Decimal(str(body.percentual_cliente or 0)))

    disputa.status = "FINALIZADA"
    disputa.resolucao = body.resolucao.value
    disputa.percentual_cliente = percentual_cliente
    disputa.observacao = body.observacao
    disputa.resolvido_por = admin.id
    disputa.resolvido_em = datetime.utcnow()

    # Liquida o escrow conforme a decisão e encerra a OS.
    order_result = await db.execute(
        select(OrdemServico).where(OrdemServico.id == disputa.ordem_servico_id).with_for_update()
    )
    order = order_result.scalar_one_or_none()
    financeiro = None
    if order:
        held = await escrow.find_held_payment(db, order)
        if held is not None:
            settlement = await escrow.settle_order(
                db, order, held, percentual_cliente, body.destino_reembolso.value,
                f"Resolução de disputa ({body.resolucao.value})",
            )
            financeiro = settlement.to_dict()
        order.status = "FINALIZADO"
        if not order.data_fim:
            order.data_fim = datetime.utcnow()
        for destinatario in (order.cliente_id, await prestador_usuario_id(db, order.prestador_id)):
            notify(
                db, destinatario, "DISPUTA_RESOLVIDA", "Disputa resolvida",
                f"A disputa da {order.codigo_os} foi resolvida.", "disputa", disputa.id,
            )

    log_admin_action(db, admin, "disputa", disputa.id, "ADMIN_DISPUTA_RESOLVIDA", body.observacao,
                     extra={"resolucao": body.resolucao.value, "financeiro": financeiro})
    await db.commit()
    return success_response({**_disputa_to_dict(disputa), "financeiro": financeiro})
