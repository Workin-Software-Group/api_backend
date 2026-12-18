from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete
from datetime import date, datetime, time, timezone
from typing import Literal
from uuid import UUID
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.models import (
    Usuario, Prestador, DisponibilidadePrestador, BloqueioAgenda,
    Solicitacao, Proposta, OrdemServico,
)
from app.schemas.schedule import AvailabilityUpdate, BlockCreate, EventCreate
from app.core.datas import para_utc
from app.core.responses import AppError, success_response, error_response
from app.services.schedule import (
    check_request_availability, check_schedule_conflicts, intervalo_atendimento,
    lock_client_schedule, lock_provider_schedule,
)

router = APIRouter()


def _slot_to_dict(s: DisponibilidadePrestador) -> dict:
    return {
        "id": s.id,
        "dia_semana": s.dia_semana,
        "hora_inicio": str(s.hora_inicio) if s.hora_inicio else None,
        "hora_fim": str(s.hora_fim) if s.hora_fim else None,
    }


def _block_to_dict(b: BloqueioAgenda, *, publico: bool = False) -> dict:
    return {
        "id": b.id,
        "inicio": b.inicio.replace(tzinfo=timezone.utc).isoformat() if b.inicio else None,
        "fim": b.fim.replace(tzinfo=timezone.utc).isoformat() if b.fim else None,
        "motivo": None if publico and b.titulo is not None else b.motivo,
    }


def _event_to_dict(evento: BloqueioAgenda) -> dict:
    dados = _block_to_dict(evento)
    descricao = dados.pop("motivo")
    return {
        **dados,
        "titulo": evento.titulo,
        "local": evento.local,
        "descricao": descricao,
        "dia_inteiro": evento.dia_inteiro,
    }


async def _prestador_da_agenda(db: AsyncSession, usuario: Usuario) -> Prestador | None:
    return await db.scalar(select(Prestador).where(Prestador.usuario_id == usuario.id))


@router.get("/availability/{prestador_id}")
async def get_availability(prestador_id: str, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(DisponibilidadePrestador)
        .where(DisponibilidadePrestador.prestador_id == prestador_id)
        .order_by(DisponibilidadePrestador.dia_semana)
    )
    slots = result.scalars().all()
    return success_response([_slot_to_dict(s) for s in slots])


@router.put("/availability")
async def update_availability(
    body: AvailabilityUpdate,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    pres_result = await db.execute(select(Prestador).where(Prestador.usuario_id == current_user.id))
    prestador = pres_result.scalar_one_or_none()
    if not prestador:
        return error_response("FORBIDDEN", "Apenas prestadores podem gerenciar agenda", status_code=403)

    # Delete existing slots
    await db.execute(
        delete(DisponibilidadePrestador).where(DisponibilidadePrestador.prestador_id == prestador.id)
    )

    from datetime import time as t
    new_slots = []
    for slot in body.slots:
        try:
            hi = datetime.strptime(slot.hora_inicio, "%H:%M").time()
            hf = datetime.strptime(slot.hora_fim, "%H:%M").time()
        except ValueError:
            return error_response("INVALID_TIME", "Formato de hora inválido. Use HH:MM", status_code=400)

        new_slot = DisponibilidadePrestador(
            prestador_id=prestador.id,
            dia_semana=slot.dia_semana,
            hora_inicio=hi,
            hora_fim=hf,
        )
        db.add(new_slot)
        new_slots.append(new_slot)

    await db.commit()
    for s in new_slots:
        await db.refresh(s)

    return success_response([_slot_to_dict(s) for s in new_slots])


@router.get("/blocks")
async def list_blocks(
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    pres_result = await db.execute(select(Prestador).where(Prestador.usuario_id == current_user.id))
    prestador = pres_result.scalar_one_or_none()
    if not prestador:
        return error_response("FORBIDDEN", "Apenas prestadores podem ver bloqueios", status_code=403)

    result = await db.execute(
        select(BloqueioAgenda)
        .where(BloqueioAgenda.prestador_id == prestador.id, BloqueioAgenda.titulo.is_(None))
        .order_by(BloqueioAgenda.inicio)
    )
    blocks = result.scalars().all()
    return success_response([_block_to_dict(b) for b in blocks])


@router.post("/blocks", status_code=201)
async def create_block(
    body: BlockCreate,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    pres_result = await db.execute(select(Prestador).where(Prestador.usuario_id == current_user.id))
    prestador = pres_result.scalar_one_or_none()
    if not prestador:
        return error_response("FORBIDDEN", "Apenas prestadores podem criar bloqueios", status_code=403)

    inicio, fim = para_utc(body.inicio), para_utc(body.fim)
    await lock_provider_schedule(db, prestador.id)
    await check_schedule_conflicts(db, prestador.id, inicio, fim)

    block = BloqueioAgenda(
        prestador_id=prestador.id,
        inicio=inicio,
        fim=fim,
        motivo=body.motivo,
    )
    db.add(block)
    await db.commit()
    await db.refresh(block)
    return success_response(_block_to_dict(block), status_code=201)


@router.delete("/blocks/{block_id}")
async def delete_block(
    block_id: str,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    pres_result = await db.execute(select(Prestador).where(Prestador.usuario_id == current_user.id))
    prestador = pres_result.scalar_one_or_none()
    if not prestador:
        return error_response("FORBIDDEN", "Acesso negado", status_code=403)

    result = await db.execute(
        select(BloqueioAgenda).where(
            BloqueioAgenda.id == block_id,
            BloqueioAgenda.prestador_id == prestador.id,
            BloqueioAgenda.titulo.is_(None),
        )
    )
    block = result.scalar_one_or_none()
    if not block:
        return error_response("NOT_FOUND", "Bloqueio não encontrado", status_code=404)

    await db.delete(block)
    await db.commit()
    return success_response({"message": "Bloqueio removido com sucesso"})


@router.get("/events")
@router.get("/{role}/events")
async def list_events(
    role: Literal["client", "provider"] = "provider",
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    prestador_id, cliente_id = await _dono_eventos(db, current_user, role)
    eventos = await db.scalars(
        select(BloqueioAgenda)
        .where(*_filtros_evento(prestador_id, cliente_id))
        .order_by(BloqueioAgenda.inicio)
    )
    return success_response([_event_to_dict(evento) for evento in eventos])


async def _dono_eventos(db: AsyncSession, usuario: Usuario, role: str, *, lock: bool = False):
    if role == "client" and usuario.tipo_usuario in ("CLIENTE", "AMBOS"):
        if lock:
            await lock_client_schedule(db, usuario.id)
        return None, usuario.id
    if role == "provider" and usuario.tipo_usuario in ("PRESTADOR", "AMBOS"):
        prestador = await _prestador_da_agenda(db, usuario)
        if prestador:
            if lock:
                await lock_provider_schedule(db, prestador.id)
            return prestador.id, None
    raise AppError(403, "FORBIDDEN", "Acesso negado a esta agenda.")


def _filtros_evento(prestador_id: str | None, cliente_id: str | None):
    return (
        BloqueioAgenda.prestador_id == prestador_id,
        BloqueioAgenda.cliente_id == cliente_id,
        BloqueioAgenda.titulo.is_not(None),
    )


def _consulta_evento(prestador_id: str | None, cliente_id: str | None, evento_id: str):
    return select(BloqueioAgenda).where(
        BloqueioAgenda.id == evento_id,
        *_filtros_evento(prestador_id, cliente_id),
    )


async def _salvar_evento(
    db: AsyncSession, evento: BloqueioAgenda, body: EventCreate
) -> None:
    inicio, fim = para_utc(body.inicio), para_utc(body.fim)
    await check_schedule_conflicts(
        db, evento.prestador_id, inicio, fim, cliente_id=evento.cliente_id, evento_id=evento.id,
    )
    evento.inicio = inicio
    evento.fim = fim
    evento.titulo = body.titulo
    evento.local = body.local or None
    evento.motivo = body.descricao or None
    evento.dia_inteiro = body.dia_inteiro
    db.add(evento)
    await db.commit()


@router.post("/events", status_code=201)
@router.post("/{role}/events", status_code=201)
async def create_event(
    body: EventCreate,
    role: Literal["client", "provider"] = "provider",
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    prestador_id, cliente_id = await _dono_eventos(db, current_user, role, lock=True)
    evento = BloqueioAgenda(prestador_id=prestador_id, cliente_id=cliente_id)
    await _salvar_evento(db, evento, body)
    return success_response(_event_to_dict(evento), status_code=201)


@router.put("/events/{evento_id}")
@router.put("/{role}/events/{evento_id}")
async def update_event(
    evento_id: UUID,
    body: EventCreate,
    role: Literal["client", "provider"] = "provider",
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    prestador_id, cliente_id = await _dono_eventos(db, current_user, role, lock=True)
    evento = await db.scalar(_consulta_evento(prestador_id, cliente_id, str(evento_id)))
    if not evento:
        return error_response("NOT_FOUND", "Compromisso não encontrado", status_code=404)
    await _salvar_evento(db, evento, body)
    return success_response(_event_to_dict(evento))


@router.delete("/events/{evento_id}")
@router.delete("/{role}/events/{evento_id}")
async def delete_event(
    evento_id: UUID,
    role: Literal["client", "provider"] = "provider",
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    prestador_id, cliente_id = await _dono_eventos(db, current_user, role, lock=True)
    evento = await db.scalar(_consulta_evento(prestador_id, cliente_id, str(evento_id)))
    if not evento:
        return error_response("NOT_FOUND", "Compromisso não encontrado", status_code=404)
    await db.delete(evento)
    await db.commit()
    return success_response({"message": "Compromisso removido com sucesso"})


@router.get("/requests")
async def list_scheduled_requests(
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if current_user.tipo_usuario not in ("CLIENTE", "AMBOS"):
        raise AppError(403, "FORBIDDEN", "Acesso negado a esta agenda.")
    aguardando_agendamento = (
        select(OrdemServico.id)
        .join(Proposta, Proposta.id == OrdemServico.proposta_id)
        .where(Proposta.solicitacao_id == Solicitacao.id, OrdemServico.status == "AGUARDANDO_AGENDAMENTO")
        .exists()
    )
    solicitacoes = await db.scalars(
        select(Solicitacao).where(
            Solicitacao.cliente_id == current_user.id,
            Solicitacao.data_atendimento.is_not(None),
            Solicitacao.status.in_(("ABERTA", "EM_NEGOCIACAO"))
            | ((Solicitacao.status == "FECHADA") & aguardando_agendamento),
        )
    )
    eventos = []
    for s in solicitacoes:
        inicio, fim = intervalo_atendimento(s.data_atendimento, s.hora_atendimento)
        eventos.append({
            "id": s.id,
            "titulo": s.titulo,
            "data_atendimento": s.data_atendimento.isoformat(),
            "inicio": inicio.replace(tzinfo=timezone.utc).isoformat(),
            "fim": fim.replace(tzinfo=timezone.utc).isoformat(),
            "dia_inteiro": s.hora_atendimento is None,
        })
    return success_response(eventos)


@router.get("/client/request-check")
async def check_client_request_schedule(
    data_atendimento: date,
    hora_atendimento: time | None = None,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if current_user.tipo_usuario not in ("CLIENTE", "AMBOS"):
        raise AppError(403, "FORBIDDEN", "Acesso negado a esta agenda.")
    await check_request_availability(
        db, data_atendimento, hora_atendimento, cliente_id=current_user.id,
    )
    return success_response({"disponivel": True})


@router.get("/slots/{prestador_id}")
async def get_available_slots(prestador_id: str, db: AsyncSession = Depends(get_db)):
    # Return availability minus blocks for the next 30 days
    slots_result = await db.execute(
        select(DisponibilidadePrestador).where(DisponibilidadePrestador.prestador_id == prestador_id)
    )
    slots = slots_result.scalars().all()

    blocks_result = await db.execute(
        select(BloqueioAgenda).where(
            BloqueioAgenda.prestador_id == prestador_id,
            BloqueioAgenda.fim >= datetime.utcnow(),
        )
    )
    blocks = blocks_result.scalars().all()

    return success_response(
        {
            "disponibilidade": [_slot_to_dict(s) for s in slots],
            "bloqueios": [_block_to_dict(b, publico=True) for b in blocks],
        }
    )
