from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_admin
from app.core.responses import error_response, success_response
from app.models.models import Prestador, Proposta, Solicitacao, Usuario
from app.schemas.admin import AdminReasonRequest
from app.services.admin import iso, log_admin_action, money, notify, paginate

router = APIRouter()

PROPOSTAS_ABERTAS = ("ENVIADA", "CONTRAPROPOSTA")


def _solicitacao_dict(s: Solicitacao) -> dict:
    return {
        "id": s.id,
        "cliente_id": s.cliente_id,
        "categoria_id": s.categoria_id,
        "titulo": s.titulo,
        "descricao": s.descricao,
        "endereco_id": s.endereco_id,
        "urgencia": s.urgencia,
        "status": s.status,
        "criado_em": iso(s.criado_em),
    }


def _proposta_dict(p: Proposta) -> dict:
    return {
        "id": p.id,
        "solicitacao_id": p.solicitacao_id,
        "prestador_id": p.prestador_id,
        "proposta_pai_id": p.proposta_pai_id,
        "rodada_negociacao": p.rodada_negociacao,
        "valor": money(p.valor),
        "prazo_dias": p.prazo_dias,
        "mensagem": p.mensagem,
        "status": p.status,
        "criado_em": iso(p.criado_em),
    }


async def _prestador_usuario_id(db: AsyncSession, prestador_id: str) -> Optional[str]:
    result = await db.execute(select(Prestador.usuario_id).where(Prestador.id == prestador_id))
    return result.scalar_one_or_none()


@router.get("/requests")
async def list_requests(
    status: Optional[str] = Query(None),
    cliente_id: Optional[str] = Query(None),
    categoria_id: Optional[str] = Query(None),
    limit: int = Query(20, le=100),
    cursor: Optional[str] = Query(None),
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    query = select(Solicitacao)
    if status:
        query = query.where(Solicitacao.status == status)
    if cliente_id:
        query = query.where(Solicitacao.cliente_id == cliente_id)
    if categoria_id:
        query = query.where(Solicitacao.categoria_id == categoria_id)
    page, meta = await paginate(db, query, Solicitacao.criado_em, limit, cursor)
    return success_response([_solicitacao_dict(s) for s in page], meta=meta)


@router.get("/requests/{request_id}")
async def get_request(
    request_id: str,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    sol = (await db.execute(select(Solicitacao).where(Solicitacao.id == request_id))).scalar_one_or_none()
    if not sol:
        return error_response("NOT_FOUND", "Solicitação não encontrada", status_code=404)

    propostas = (
        await db.execute(
            select(Proposta)
            .where(Proposta.solicitacao_id == sol.id)
            .order_by(Proposta.prestador_id, Proposta.rodada_negociacao, Proposta.criado_em)
        )
    ).scalars().all()

    data = _solicitacao_dict(sol)
    data["propostas"] = [_proposta_dict(p) for p in propostas]
    return success_response(data)


@router.patch("/requests/{request_id}/cancel")
async def cancel_request(
    request_id: str,
    body: AdminReasonRequest,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Solicitacao).where(Solicitacao.id == request_id).with_for_update())
    sol = result.scalar_one_or_none()
    if not sol:
        return error_response("NOT_FOUND", "Solicitação não encontrada", status_code=404)
    if sol.status not in ("ABERTA", "EM_NEGOCIACAO"):
        return error_response("INVALID_STATUS", "Solicitação não pode ser cancelada neste status", status_code=400)

    antes = sol.status
    sol.status = "CANCELADA"

    # Encerra também as negociações em andamento dessa solicitação.
    abertas = (
        await db.execute(
            select(Proposta).where(Proposta.solicitacao_id == sol.id, Proposta.status.in_(PROPOSTAS_ABERTAS))
        )
    ).scalars().all()
    for proposta in abertas:
        proposta.status = "CANCELADA"
        notify(
            db, await _prestador_usuario_id(db, proposta.prestador_id),
            "Uma negociação foi encerrada pela administração", body.motivo, "proposta", proposta.id,
        )

    log_admin_action(
        db, admin, "solicitacao", sol.id, "ADMIN_SOLICITACAO_CANCELADA", body.motivo,
        {"status": antes}, {"status": sol.status}, {"propostas_canceladas": [p.id for p in abertas]},
    )
    notify(db, sol.cliente_id, "Sua solicitação foi cancelada pela administração", body.motivo, "solicitacao", sol.id)
    await db.commit()
    return success_response({**_solicitacao_dict(sol), "propostas_canceladas": len(abertas)})


@router.get("/proposals/{proposal_id}")
async def get_proposal(
    proposal_id: str,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    proposta = (await db.execute(select(Proposta).where(Proposta.id == proposal_id))).scalar_one_or_none()
    if not proposta:
        return error_response("NOT_FOUND", "Proposta não encontrada", status_code=404)

    # Todas as rodadas entre este prestador e esta solicitação.
    historico = (
        await db.execute(
            select(Proposta)
            .where(
                Proposta.solicitacao_id == proposta.solicitacao_id,
                Proposta.prestador_id == proposta.prestador_id,
            )
            .order_by(Proposta.rodada_negociacao, Proposta.criado_em)
        )
    ).scalars().all()

    data = _proposta_dict(proposta)
    data["historico"] = [_proposta_dict(p) for p in historico]
    return success_response(data)


@router.patch("/proposals/{proposal_id}/cancel")
async def cancel_proposal(
    proposal_id: str,
    body: AdminReasonRequest,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Proposta).where(Proposta.id == proposal_id).with_for_update())
    proposta = result.scalar_one_or_none()
    if not proposta:
        return error_response("NOT_FOUND", "Proposta não encontrada", status_code=404)
    if proposta.status not in PROPOSTAS_ABERTAS:
        return error_response("INVALID_STATUS", "Proposta não pode ser cancelada neste status", status_code=400)

    antes = proposta.status
    proposta.status = "CANCELADA"

    sol = (await db.execute(select(Solicitacao).where(Solicitacao.id == proposta.solicitacao_id))).scalar_one_or_none()
    log_admin_action(
        db, admin, "proposta", proposta.id, "ADMIN_PROPOSTA_CANCELADA", body.motivo,
        {"status": antes}, {"status": proposta.status},
    )
    notify(
        db, await _prestador_usuario_id(db, proposta.prestador_id),
        "Sua proposta foi cancelada pela administração", body.motivo, "proposta", proposta.id,
    )
    if sol:
        notify(db, sol.cliente_id, "Uma proposta foi cancelada pela administração", body.motivo, "proposta", proposta.id)
    await db.commit()
    return success_response(_proposta_dict(proposta))
