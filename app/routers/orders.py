from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from typing import Optional
from datetime import datetime, timezone
from decimal import Decimal
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.models import (
    Usuario,
    Prestador,
    OrdemServico,
    Proposta,
    Solicitacao,
)
from app.schemas.orders import ScheduleOrderRequest, CancelOrderRequest
from app.core.datas import horario_br, para_utc
from app.core.responses import success_response, error_response
from app.services import escrow
from app.services import payment as payment_service
from app.services.notifications import notify
from app.services.schedule import check_order_schedule, intervalo_atendimento

router = APIRouter()


def _titulo_os(o: OrdemServico) -> str:
    sol = o.proposta.solicitacao if o.proposta else None
    return f"{o.codigo_os} · {sol.titulo}" if sol else o.codigo_os


def _order_query(order_id: str):
    return (
        select(OrdemServico)
        .where(OrdemServico.id == order_id)
        .options(
            selectinload(OrdemServico.cliente),
            selectinload(OrdemServico.prestador).selectinload(Prestador.usuario),
            selectinload(OrdemServico.chat),
            selectinload(OrdemServico.proposta)
            .selectinload(Proposta.solicitacao)
            .selectinload(Solicitacao.endereco),
        )
    )


def _order_to_dict(o: OrdemServico) -> dict:
    solicitacao = o.proposta.solicitacao if o.proposta else None
    endereco = solicitacao.endereco if solicitacao else None
    prestador_usuario = o.prestador.usuario if o.prestador else None

    return {
        "id": o.id,
        "codigo_os": o.codigo_os,
        "status": o.status,
        "valor_final": float(o.valor_final) if o.valor_final else None,
        "data_agendada": o.data_agendada.isoformat() if o.data_agendada else None,
        "data_atendimento": solicitacao.data_atendimento.isoformat() if solicitacao and solicitacao.data_atendimento else None,
        "hora_atendimento": solicitacao.hora_atendimento.strftime("%H:%M") if solicitacao and solicitacao.hora_atendimento else None,
        "inicio_atendimento": (
            intervalo_atendimento(solicitacao.data_atendimento, solicitacao.hora_atendimento)[0].isoformat()
            if solicitacao and solicitacao.data_atendimento else None
        ),
        "data_inicio": o.data_inicio.isoformat() if o.data_inicio else None,
        "data_fim": o.data_fim.isoformat() if o.data_fim else None,
        "cliente_id": o.cliente_id,
        "prestador_id": o.prestador_id,
        "proposta_id": o.proposta_id,
        "cliente_aprovou": o.cliente_aprovou,
        "chat_id": o.chat.id if o.chat else None,
        "servico_titulo": solicitacao.titulo if solicitacao else None,
        "cliente": {
            "id": o.cliente.id,
            "nome": o.cliente.nome,
            "foto_perfil": o.cliente.foto_perfil,
        }
        if o.cliente
        else None,
        "prestador": {
            "id": o.prestador.id,
            "usuario_id": prestador_usuario.id if prestador_usuario else None,
            "nome": prestador_usuario.nome if prestador_usuario else "Prestador",
            "foto_perfil": prestador_usuario.foto_perfil if prestador_usuario else None,
        }
        if o.prestador
        else None,
        "endereco": {
            "rua": endereco.rua,
            "numero": endereco.numero,
            "bairro": endereco.bairro,
            "cidade": endereco.cidade,
            "estado": endereco.estado,
            "latitude": float(endereco.latitude) if endereco.latitude else None,
            "longitude": float(endereco.longitude) if endereco.longitude else None,
        }
        if endereco
        else None,
        "criado_em": o.criado_em.isoformat() if o.criado_em else None,
    }


@router.get("")
async def list_orders(
    status: Optional[str] = Query(None),
    role: Optional[str] = Query(None),
    limit: int = Query(20, le=100),
    cursor: Optional[str] = Query(None),
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    pres_result = await db.execute(select(Prestador).where(Prestador.usuario_id == current_user.id))
    prestador = pres_result.scalar_one_or_none()

    if role == "provider" and prestador and current_user.tipo_usuario in ("PRESTADOR", "AMBOS"):
        query = select(OrdemServico).where(OrdemServico.prestador_id == prestador.id)
    elif role == "client":
        query = select(OrdemServico).where(OrdemServico.cliente_id == current_user.id)
    elif prestador and current_user.tipo_usuario == "PRESTADOR":
        query = select(OrdemServico).where(OrdemServico.prestador_id == prestador.id)
    else:
        query = select(OrdemServico).where(OrdemServico.cliente_id == current_user.id)

    if status:
        statuses = [s.strip() for s in status.split(",") if s.strip()]
        if len(statuses) == 1:
            query = query.where(OrdemServico.status == statuses[0])
        elif statuses:
            query = query.where(OrdemServico.status.in_(statuses))
    if cursor:
        query = query.where(OrdemServico.criado_em < cursor)

    query = (
        query.options(
            selectinload(OrdemServico.cliente),
            selectinload(OrdemServico.prestador).selectinload(Prestador.usuario),
            selectinload(OrdemServico.chat),
            selectinload(OrdemServico.proposta)
            .selectinload(Proposta.solicitacao)
            .selectinload(Solicitacao.endereco),
        )
        .order_by(OrdemServico.criado_em.desc())
        .limit(limit + 1)
    )
    result = await db.execute(query)
    items = result.scalars().all()

    has_more = len(items) > limit
    page = items[:limit]
    next_cursor = page[-1].criado_em.isoformat() if has_more and page else None

    return success_response(
        [_order_to_dict(o) for o in page],
        meta={"has_more": has_more, "next_cursor": next_cursor},
    )


@router.get("/{order_id}")
async def get_order(
    order_id: str,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(_order_query(order_id))
    order = result.scalar_one_or_none()
    if not order:
        return error_response("NOT_FOUND", "Ordem de serviço não encontrada", status_code=404)

    pres_result = await db.execute(select(Prestador).where(Prestador.usuario_id == current_user.id))
    prestador = pres_result.scalar_one_or_none()
    is_owner = order.cliente_id == current_user.id or (prestador and order.prestador_id == prestador.id)
    if not is_owner:
        return error_response("FORBIDDEN", "Acesso negado", status_code=403)

    return success_response(_order_to_dict(order))


@router.patch("/{order_id}/schedule")
async def schedule_order(
    order_id: str,
    body: ScheduleOrderRequest,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Trava a OS: o pagamento (webhook) também muda o status dela.
    result = await db.execute(_order_query(order_id).with_for_update())
    order = result.scalar_one_or_none()
    if not order:
        return error_response("NOT_FOUND", "Ordem de serviço não encontrada", status_code=404)

    pres_result = await db.execute(select(Prestador).where(Prestador.usuario_id == current_user.id))
    prestador = pres_result.scalar_one_or_none()
    if not prestador or order.prestador_id != prestador.id:
        return error_response("FORBIDDEN", "Apenas o prestador pode agendar", status_code=403)

    # Agenda (ou muda a data) antes do pagamento; depois de pago, só reagenda.
    if order.status not in ("AGUARDANDO_AGENDAMENTO", "AGUARDANDO_PAGAMENTO", "PAGAMENTO_CONFIRMADO", "AGENDADO"):
        return error_response("INVALID_STATUS", "Ordem não pode ser agendada neste status", status_code=400)

    data_agendada = para_utc(body.data_agendada)
    if data_agendada <= datetime.utcnow():
        return error_response("INVALID_DATE", "Escolha uma data futura", field="data_agendada", status_code=400)

    await check_order_schedule(db, order, data_agendada)
    pago = order.status in ("PAGAMENTO_CONFIRMADO", "AGENDADO")
    order.data_agendada = data_agendada
    order.status = "AGENDADO" if pago else "AGUARDANDO_PAGAMENTO"
    # Data nova: o lembrete de pagamento vale de novo para ela.
    order.lembrete_pagamento_em = None
    quando = horario_br(data_agendada)
    if pago:
        titulo, corpo = "Serviço agendado", f"{_titulo_os(order)} foi agendado para {quando}."
    else:
        titulo = "Pague para confirmar o agendamento"
        corpo = f"{_titulo_os(order)} foi marcado para {quando}. Faça o pagamento para confirmar."
    notify(db, order.cliente_id, "OS_AGENDADA", titulo, corpo, "ordem_cliente", order.id)
    await db.commit()
    return success_response(_order_to_dict(order))


@router.patch("/{order_id}/start")
async def start_order(
    order_id: str,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Trava a OS: cancelamento e aprovação mexem no dinheiro e no status ao mesmo tempo.
    result = await db.execute(_order_query(order_id).with_for_update())
    order = result.scalar_one_or_none()
    if not order:
        return error_response("NOT_FOUND", "Ordem de serviço não encontrada", status_code=404)

    pres_result = await db.execute(select(Prestador).where(Prestador.usuario_id == current_user.id))
    prestador = pres_result.scalar_one_or_none()
    if not prestador or order.prestador_id != prestador.id:
        return error_response("FORBIDDEN", "Apenas o prestador pode iniciar a OS", status_code=403)

    if order.status != "AGENDADO":
        return error_response("INVALID_STATUS", "Ordem não pode ser iniciada neste status", status_code=400)

    order.status = "EM_ANDAMENTO"
    order.data_inicio = datetime.utcnow()
    notify(
        db, order.cliente_id, "OS_EM_ANDAMENTO", "Serviço iniciado",
        f"O prestador iniciou {_titulo_os(order)}.", "ordem_cliente", order.id,
    )
    await db.commit()
    return success_response(_order_to_dict(order))


@router.patch("/{order_id}/complete")
async def complete_order(
    order_id: str,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(_order_query(order_id).with_for_update())
    order = result.scalar_one_or_none()
    if not order:
        return error_response("NOT_FOUND", "Ordem de serviço não encontrada", status_code=404)

    pres_result = await db.execute(select(Prestador).where(Prestador.usuario_id == current_user.id))
    prestador = pres_result.scalar_one_or_none()
    if not prestador or order.prestador_id != prestador.id:
        return error_response("FORBIDDEN", "Apenas o prestador pode marcar como concluída", status_code=403)

    if order.status != "EM_ANDAMENTO":
        return error_response("INVALID_STATUS", "Ordem não pode ser concluída neste status", status_code=400)

    order.status = "CONCLUIDO"
    order.data_fim = datetime.utcnow()
    notify(
        db, order.cliente_id, "OS_CONCLUIDA", "Serviço concluído",
        f"{_titulo_os(order)} foi marcado como concluído. Confira e aprove para liberar o pagamento.",
        "ordem_cliente", order.id,
    )
    await db.commit()
    return success_response(_order_to_dict(order))


@router.patch("/{order_id}/approve")
async def approve_order(
    order_id: str,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(_order_query(order_id).with_for_update())
    order = result.scalar_one_or_none()
    if not order:
        return error_response("NOT_FOUND", "Ordem de serviço não encontrada", status_code=404)

    if order.cliente_id != current_user.id:
        return error_response("FORBIDDEN", "Apenas o cliente pode aprovar", status_code=403)

    if order.status != "CONCLUIDO":
        return error_response("INVALID_STATUS", "Ordem não pode ser aprovada neste status", status_code=400)

    # Libera 100% do valor do serviço ao prestador; a taxa do cliente fica com a plataforma.
    await escrow.release_to_provider(
        db, order, order.prestador.usuario_id if order.prestador else None,
        f"Cliente aprovou {_titulo_os(order)}", aprovado_pelo_cliente=True,
    )
    await db.commit()
    return success_response(_order_to_dict(order))


@router.patch("/{order_id}/cancel")
async def cancel_order(
    order_id: str,
    body: CancelOrderRequest,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(_order_query(order_id).with_for_update())
    order = result.scalar_one_or_none()
    if not order:
        return error_response("NOT_FOUND", "Ordem de serviço não encontrada", status_code=404)

    pres_result = await db.execute(select(Prestador).where(Prestador.usuario_id == current_user.id))
    prestador = pres_result.scalar_one_or_none()

    is_client = order.cliente_id == current_user.id
    is_provider = prestador and order.prestador_id == prestador.id

    if not is_client and not is_provider:
        return error_response("FORBIDDEN", "Acesso negado", status_code=403)

    if order.status not in ("AGUARDANDO_AGENDAMENTO", "AGUARDANDO_PAGAMENTO", "PAGAMENTO_CONFIRMADO", "AGENDADO"):
        return error_response("INVALID_STATUS", "Ordem não pode ser cancelada neste status", status_code=400)

    if order.status in ("AGUARDANDO_AGENDAMENTO", "AGUARDANDO_PAGAMENTO"):
        # Encerra o Pix em aberto; se ele for pago mesmo assim, a captura vê a OS cancelada e estorna.
        order.status = "CANCELADO"
        await payment_service.cancel_pending_for_order(db, order)
    else:
        # Cancelamento antes do serviço começar: devolve ao cliente tudo o que pagou, taxa incluída.
        held = await escrow.find_held_payment(db, order)
        if held is not None:
            await escrow.settle_order(
                db, order, held, Decimal("100"), escrow.DESTINO_GATEWAY, "Cancelamento da OS"
            )
    order.status = "CANCELADO"
    if is_client:
        destinatario, entidade, quem = order.prestador.usuario_id if order.prestador else None, "ordem_prestador", "O cliente"
    else:
        destinatario, entidade, quem = order.cliente_id, "ordem_cliente", "O prestador"
    notify(
        db, destinatario, "OS_CANCELADA", "Ordem de serviço cancelada",
        f"{quem} cancelou {_titulo_os(order)}.", entidade, order.id,
    )
    await db.commit()
    return success_response(_order_to_dict(order))
