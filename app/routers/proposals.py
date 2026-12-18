from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from sqlalchemy.orm import selectinload
from typing import Optional
from datetime import datetime
from app.core.database import get_db
from app.core.datas import BR_TZ
from app.core.dependencies import get_current_user
from app.core.config import settings
from app.models.models import (
    Usuario, Prestador, Solicitacao, Proposta, OrdemServico, Chat
)
from app.schemas.proposals import ProposalCreate, CounterProposalCreate
from app.core.responses import success_response, error_response, kyc_pendente
from app.services.notifications import notify, prestador_usuario_id
from app.services.schedule import check_request_availability
router = APIRouter()


def _proposta_to_dict(p: Proposta, sol: Optional[Solicitacao] = None) -> dict:
    prestador_usuario = p.prestador.usuario if p.prestador else None
    return {
        "id": p.id,
        "solicitacao_id": p.solicitacao_id,
        "prestador_id": p.prestador_id,
        "proposta_pai_id": p.proposta_pai_id,
        "rodada_negociacao": p.rodada_negociacao,
        "valor": float(p.valor) if p.valor else None,
        "prazo_dias": p.prazo_dias,
        "mensagem": p.mensagem,
        "status": p.status,
        "criado_em": p.criado_em.isoformat() if p.criado_em else None,
        "prestador": {
            "id": p.prestador.id,
            "usuario_id": prestador_usuario.id if prestador_usuario else None,
            "nome": prestador_usuario.nome if prestador_usuario else "Prestador",
            "foto_perfil": prestador_usuario.foto_perfil if prestador_usuario else None,
            "avaliacao": float(p.prestador.avaliacao or 0) if p.prestador else 0,
        }
        if p.prestador
        else None,
        "solicitacao": {
            "id": sol.id,
            "titulo": sol.titulo,
            "status": sol.status,
            "urgencia": sol.urgencia,
            "data_atendimento": sol.data_atendimento.isoformat() if sol.data_atendimento else None,
            "hora_atendimento": sol.hora_atendimento.strftime("%H:%M") if sol.hora_atendimento else None,
            "cliente_nome": sol.cliente.nome if sol.cliente else None,
        }
        if sol
        else None,
    }


def _gerar_codigo_os(ano: int, seq: int) -> str:
    return f"OS-{ano}-{seq:05d}"


async def _resposta_proposta_criada(db: AsyncSession, proposta_id: str):
    proposta = await db.scalar(
        select(Proposta).where(Proposta.id == proposta_id).options(
            selectinload(Proposta.prestador).selectinload(Prestador.usuario),
            selectinload(Proposta.solicitacao).selectinload(Solicitacao.cliente),
        )
    )
    return success_response(_proposta_to_dict(proposta, proposta.solicitacao), status_code=201)


@router.post("", status_code=201)
async def create_proposal(
    body: ProposalCreate,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if current_user.tipo_usuario not in ("PRESTADOR", "AMBOS"):
        return error_response("FORBIDDEN", "Apenas prestadores podem enviar propostas", status_code=403)

    if not current_user.is_verificado:
        return error_response(
            "KYC_REQUIRED",
            "É necessário concluir a verificação de identidade (KYC) para enviar propostas",
            status_code=403,
        )

    pres_result = await db.execute(select(Prestador).where(Prestador.usuario_id == current_user.id))
    prestador = pres_result.scalar_one_or_none()
    if not prestador:
        return error_response("NOT_FOUND", "Perfil de prestador não encontrado", status_code=404)

    sol_result = await db.execute(select(Solicitacao).where(Solicitacao.id == body.solicitacao_id))
    sol = sol_result.scalar_one_or_none()
    if not sol:
        return error_response("NOT_FOUND", "Solicitação não encontrada", status_code=404)
    if sol.status not in ("ABERTA", "EM_NEGOCIACAO"):
        return error_response("INVALID_STATUS", "Solicitação não aceita propostas", status_code=400)
    if sol.prestador_id and sol.prestador_id != prestador.id:
        return error_response("FORBIDDEN", "Solicitação direcionada a outro prestador", status_code=403)
    if sol.cliente_id == current_user.id:
        return error_response("FORBIDDEN", "Você não pode propor na própria solicitação", status_code=403)
    await check_request_availability(
        db, sol.data_atendimento, sol.hora_atendimento,
        cliente_id=sol.cliente_id, prestador_id=prestador.id,
    )

    # Check for existing active proposal from this provider
    existing = await db.execute(
        select(Proposta).where(
            Proposta.solicitacao_id == body.solicitacao_id,
            Proposta.prestador_id == prestador.id,
            Proposta.status == "ENVIADA",
        )
    )
    if existing.scalar_one_or_none():
        return error_response("DUPLICATE_PROPOSAL", "Você já enviou uma proposta para esta solicitação", status_code=409)

    proposta = Proposta(
        solicitacao_id=body.solicitacao_id,
        prestador_id=prestador.id,
        valor=body.valor,
        prazo_dias=(
            (sol.data_atendimento - datetime.now(BR_TZ).date()).days
            if sol.data_atendimento else body.prazo_dias
        ),
        mensagem=body.mensagem,
        status="ENVIADA",
        rodada_negociacao=1,
    )
    db.add(proposta)
    sol.status = "EM_NEGOCIACAO"
    notify(
        db, sol.cliente_id, "PROPOSTA_RECEBIDA", "Nova proposta recebida",
        f"{current_user.nome} enviou uma proposta para \"{sol.titulo}\".",
        "solicitacao_cliente", sol.id,
    )
    await db.commit()
    return await _resposta_proposta_criada(db, proposta.id)


@router.post("/{proposal_id}/counter")
async def counter_proposal(
    proposal_id: str,
    body: CounterProposalCreate,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if bloqueio := kyc_pendente(current_user, "negociar propostas"):
        return bloqueio
    result = await db.execute(select(Proposta).where(Proposta.id == proposal_id))
    proposta = result.scalar_one_or_none()
    if not proposta:
        return error_response("NOT_FOUND", "Proposta não encontrada", status_code=404)

    if proposta.status not in ("ENVIADA", "CONTRAPROPOSTA"):
        return error_response("INVALID_STATUS", "Proposta não pode receber contraproposta", status_code=400)

    if proposta.rodada_negociacao >= settings.MAX_NEGOTIATION_ROUNDS:
        return error_response("MAX_ROUNDS", "Limite de rodadas de negociação atingido", status_code=400)

    # Verify the user is either the client (for the request) or provider (for the proposal)
    sol_result = await db.execute(select(Solicitacao).where(Solicitacao.id == proposta.solicitacao_id))
    sol = sol_result.scalar_one_or_none()

    pres_result = await db.execute(select(Prestador).where(Prestador.usuario_id == current_user.id))
    prestador = pres_result.scalar_one_or_none()

    is_client = sol and sol.cliente_id == current_user.id
    is_provider = prestador and proposta.prestador_id == prestador.id

    if not is_client and not is_provider:
        return error_response("FORBIDDEN", "Acesso negado", status_code=403)

    await check_request_availability(
        db, sol.data_atendimento, sol.hora_atendimento,
        cliente_id=sol.cliente_id, prestador_id=proposta.prestador_id,
    )
    proposta.status = "CANCELADA"

    nova_proposta = Proposta(
        solicitacao_id=proposta.solicitacao_id,
        prestador_id=proposta.prestador_id,
        proposta_pai_id=proposta.id,
        rodada_negociacao=proposta.rodada_negociacao + 1,
        valor=body.valor,
        prazo_dias=(
            (sol.data_atendimento - datetime.now(BR_TZ).date()).days
            if sol.data_atendimento else body.prazo_dias or proposta.prazo_dias
        ),
        mensagem=body.mensagem,
        status="CONTRAPROPOSTA",
    )
    db.add(nova_proposta)
    if is_client:
        notify(
            db, await prestador_usuario_id(db, proposta.prestador_id), "CONTRAPROPOSTA",
            "Nova contraproposta", f"O cliente enviou uma contraproposta para \"{sol.titulo}\".",
            "solicitacao_prestador", sol.id,
        )
    else:
        notify(
            db, sol.cliente_id, "CONTRAPROPOSTA", "Nova contraproposta",
            f"{current_user.nome} enviou uma contraproposta para \"{sol.titulo}\".",
            "solicitacao_cliente", sol.id,
        )
    await db.commit()
    return await _resposta_proposta_criada(db, nova_proposta.id)


@router.get("")
async def list_proposals(
    solicitacao_id: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    limit: int = Query(20, le=100),
    cursor: Optional[str] = Query(None),
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    pres_result = await db.execute(select(Prestador).where(Prestador.usuario_id == current_user.id))
    prestador = pres_result.scalar_one_or_none()

    query = select(Proposta)

    if current_user.tipo_usuario == "PRESTADOR" and prestador:
        query = query.where(Proposta.prestador_id == prestador.id)
    elif current_user.tipo_usuario in ("CLIENTE", "AMBOS"):
        # Client sees proposals on their requests
        client_sol = select(Solicitacao.id).where(Solicitacao.cliente_id == current_user.id)
        query = query.where(Proposta.solicitacao_id.in_(client_sol))

    if solicitacao_id:
        query = query.where(Proposta.solicitacao_id == solicitacao_id)
    if status:
        query = query.where(Proposta.status == status)
    if cursor:
        query = query.where(Proposta.criado_em < cursor)

    query = (
        query.options(
            selectinload(Proposta.prestador).selectinload(Prestador.usuario),
            selectinload(Proposta.solicitacao).selectinload(Solicitacao.cliente),
        )
        .order_by(Proposta.criado_em.desc())
        .limit(limit + 1)
    )
    result = await db.execute(query)
    items = result.scalars().all()

    has_more = len(items) > limit
    page = items[:limit]
    next_cursor = page[-1].criado_em.isoformat() if has_more and page else None

    return success_response(
        [_proposta_to_dict(p, p.solicitacao) for p in page],
        meta={"has_more": has_more, "next_cursor": next_cursor},
    )


@router.get("/{proposal_id}/history")
async def get_proposal_history(
    proposal_id: str,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Proposta)
        .where(Proposta.id == proposal_id)
        .options(selectinload(Proposta.prestador).selectinload(Prestador.usuario))
    )
    proposta = result.scalar_one_or_none()
    if not proposta:
        return error_response("NOT_FOUND", "Proposta não encontrada", status_code=404)

    sol_result = await db.execute(
        select(Solicitacao)
        .where(Solicitacao.id == proposta.solicitacao_id)
        .options(selectinload(Solicitacao.cliente))
    )
    sol = sol_result.scalar_one_or_none()

    pres_result = await db.execute(select(Prestador).where(Prestador.usuario_id == current_user.id))
    prestador = pres_result.scalar_one_or_none()

    is_client = sol and sol.cliente_id == current_user.id
    is_provider = prestador and proposta.prestador_id == prestador.id
    if not is_client and not is_provider:
        return error_response("FORBIDDEN", "Acesso negado", status_code=403)

    # Get full chain
    history = []
    current = proposta
    while current:
        history.append(_proposta_to_dict(current, sol))
        if current.proposta_pai_id:
            pai_result = await db.execute(
                select(Proposta)
                .where(Proposta.id == current.proposta_pai_id)
                .options(selectinload(Proposta.prestador).selectinload(Prestador.usuario))
            )
            current = pai_result.scalar_one_or_none()
        else:
            current = None

    history.reverse()
    return success_response(history)


@router.patch("/{proposal_id}/accept")
async def accept_proposal(
    proposal_id: str,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if bloqueio := kyc_pendente(current_user, "aceitar propostas"):
        return bloqueio
    result = await db.execute(
        select(Proposta)
        .where(Proposta.id == proposal_id)
        .options(
            selectinload(Proposta.prestador).selectinload(Prestador.usuario),
        )
    )
    proposta = result.scalar_one_or_none()
    if not proposta:
        return error_response("NOT_FOUND", "Proposta não encontrada", status_code=404)

    sol_result = await db.execute(select(Solicitacao).where(Solicitacao.id == proposta.solicitacao_id))
    sol = sol_result.scalar_one_or_none()

    pres_result = await db.execute(select(Prestador).where(Prestador.usuario_id == current_user.id))
    prestador = pres_result.scalar_one_or_none()

    is_client = sol and sol.cliente_id == current_user.id
    is_provider = prestador and proposta.prestador_id == prestador.id

    # Rodadas ímpares são enviadas pelo prestador (vez do cliente responder),
    # rodadas pares são contrapropostas do cliente (vez do prestador responder)
    sender_is_provider = proposta.rodada_negociacao % 2 == 1
    if sender_is_provider and not is_client:
        return error_response("FORBIDDEN", "Apenas o cliente pode aceitar esta proposta", status_code=403)
    if not sender_is_provider and not is_provider:
        return error_response("FORBIDDEN", "Apenas o prestador pode aceitar esta contraproposta", status_code=403)

    if proposta.status not in ("ENVIADA", "CONTRAPROPOSTA"):
        return error_response("INVALID_STATUS", "Proposta não pode ser aceita", status_code=400)

    await check_request_availability(
        db, sol.data_atendimento, sol.hora_atendimento,
        cliente_id=sol.cliente_id, prestador_id=proposta.prestador_id,
    )
    # Atomic: accept proposal, close others, create OS
    proposta.status = "ACEITA"
    sol.status = "FECHADA"

    # Cancel other proposals for same request
    other_result = await db.execute(
        select(Proposta).where(
            Proposta.solicitacao_id == sol.id,
            Proposta.id != proposta.id,
            Proposta.status.in_(["ENVIADA", "CONTRAPROPOSTA"]),
        )
    )
    for other in other_result.scalars().all():
        other.status = "CANCELADA"

    # Generate OS code
    ano = datetime.utcnow().year
    seq_result = await db.execute(
        select(func.count()).select_from(OrdemServico)
    )
    seq = (seq_result.scalar() or 0) + 1
    codigo_os = _gerar_codigo_os(ano, seq)

    ordem = OrdemServico(
        codigo_os=codigo_os,
        proposta_id=proposta.id,
        cliente_id=sol.cliente_id,
        prestador_id=proposta.prestador_id,
        # O prestador agenda primeiro; o cliente paga ao receber a data (ver orders.schedule_order).
        status="AGUARDANDO_AGENDAMENTO",
        valor_final=proposta.valor,
    )
    db.add(ordem)
    await db.flush()  # gera ordem.id para a notificação e para o chat
    # Chat liberado desde a criação: cliente e prestador combinam a data antes do pagamento.
    db.add(Chat(ordem_servico_id=ordem.id))

    if sender_is_provider:
        notify(
            db, proposta.prestador.usuario_id if proposta.prestador else None, "PROPOSTA_ACEITA",
            "Proposta aceita!",
            f"Sua proposta para \"{sol.titulo}\" foi aceita ({codigo_os}). Combine com o cliente e agende o serviço.",
            "ordem_prestador", ordem.id,
        )
    else:
        notify(
            db, sol.cliente_id, "PROPOSTA_ACEITA", "Contraproposta aceita!",
            f"O prestador aceitou sua contraproposta para \"{sol.titulo}\". Ele vai agendar o serviço com você.",
            "ordem_cliente", ordem.id,
        )

    # Os relacionamentos precisam ser serializados enquanto os dados carregados
    # ainda estao disponiveis na sessao assincrona. Isso evita um lazy load ao
    # montar a resposta depois do commit (MissingGreenlet).
    proposta_data = _proposta_to_dict(proposta)
    await db.commit()
    await db.refresh(ordem)

    return success_response(
        {
            "proposta": proposta_data,
            "ordem_servico": {
                "id": ordem.id,
                "codigo_os": ordem.codigo_os,
                "status": ordem.status,
                "valor_final": float(ordem.valor_final) if ordem.valor_final else None,
            },
        }
    )


@router.patch("/{proposal_id}/reject")
async def reject_proposal(
    proposal_id: str,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Proposta).where(Proposta.id == proposal_id))
    proposta = result.scalar_one_or_none()
    if not proposta:
        return error_response("NOT_FOUND", "Proposta não encontrada", status_code=404)

    sol_result = await db.execute(select(Solicitacao).where(Solicitacao.id == proposta.solicitacao_id))
    sol = sol_result.scalar_one_or_none()

    pres_result = await db.execute(select(Prestador).where(Prestador.usuario_id == current_user.id))
    prestador = pres_result.scalar_one_or_none()

    is_client = sol and sol.cliente_id == current_user.id
    is_provider = prestador and proposta.prestador_id == prestador.id

    sender_is_provider = proposta.rodada_negociacao % 2 == 1
    if sender_is_provider and not is_client:
        return error_response("FORBIDDEN", "Apenas o cliente pode recusar esta proposta", status_code=403)
    if not sender_is_provider and not is_provider:
        return error_response("FORBIDDEN", "Apenas o prestador pode recusar esta contraproposta", status_code=403)

    if proposta.status not in ("ENVIADA", "CONTRAPROPOSTA"):
        return error_response("INVALID_STATUS", "Proposta não pode ser recusada", status_code=400)

    proposta.status = "RECUSADA"
    if sender_is_provider:
        notify(
            db, await prestador_usuario_id(db, proposta.prestador_id), "PROPOSTA_RECUSADA",
            "Proposta recusada", f"Sua proposta para \"{sol.titulo}\" foi recusada.",
            "solicitacao_prestador", sol.id,
        )
    else:
        notify(
            db, sol.cliente_id, "PROPOSTA_RECUSADA", "Contraproposta recusada",
            f"O prestador recusou sua contraproposta para \"{sol.titulo}\".",
            "solicitacao_cliente", sol.id,
        )
    await db.commit()
    return success_response(_proposta_to_dict(proposta))


@router.patch("/{proposal_id}/cancel")
async def cancel_proposal(
    proposal_id: str,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Proposta).where(Proposta.id == proposal_id))
    proposta = result.scalar_one_or_none()
    if not proposta:
        return error_response("NOT_FOUND", "Proposta não encontrada", status_code=404)

    pres_result = await db.execute(select(Prestador).where(Prestador.usuario_id == current_user.id))
    prestador = pres_result.scalar_one_or_none()

    if not prestador or proposta.prestador_id != prestador.id:
        return error_response("FORBIDDEN", "Apenas o prestador pode cancelar sua proposta", status_code=403)

    if proposta.status not in ("ENVIADA", "CONTRAPROPOSTA"):
        return error_response("INVALID_STATUS", "Proposta não pode ser cancelada", status_code=400)

    proposta.status = "CANCELADA"
    await db.commit()
    return success_response(_proposta_to_dict(proposta))
