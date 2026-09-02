from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete
from datetime import datetime, timezone
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.models import Usuario, Prestador, DisponibilidadePrestador, BloqueioAgenda
from app.schemas.schedule import AvailabilityUpdate, BlockCreate
from app.core.responses import success_response, error_response

router = APIRouter()


def _slot_to_dict(s: DisponibilidadePrestador) -> dict:
    return {
        "id": s.id,
        "dia_semana": s.dia_semana,
        "hora_inicio": str(s.hora_inicio) if s.hora_inicio else None,
        "hora_fim": str(s.hora_fim) if s.hora_fim else None,
    }


def _block_to_dict(b: BloqueioAgenda) -> dict:
    return {
        "id": b.id,
        "inicio": b.inicio.isoformat() if b.inicio else None,
        "fim": b.fim.isoformat() if b.fim else None,
        "motivo": b.motivo,
    }


def _public_block_to_dict(b: BloqueioAgenda) -> dict:
    return {
        "inicio": b.inicio.isoformat() if b.inicio else None,
        "fim": b.fim.isoformat() if b.fim else None,
    }


@router.get("/availability/{prestador_id}")
async def get_availability(prestador_id: str, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(DisponibilidadePrestador)
        .join(DisponibilidadePrestador.prestador)
        .join(Prestador.usuario)
        .where(DisponibilidadePrestador.prestador_id == prestador_id)
        .where(Prestador.is_ativo == True, Usuario.is_ativo == True)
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
        .where(BloqueioAgenda.prestador_id == prestador.id)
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

    if body.inicio >= body.fim:
        return error_response("INVALID_PERIOD", "Data de início deve ser anterior à data de fim", status_code=400)

    block = BloqueioAgenda(
        prestador_id=prestador.id,
        inicio=body.inicio,
        fim=body.fim,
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
            BloqueioAgenda.id == block_id, BloqueioAgenda.prestador_id == prestador.id
        )
    )
    block = result.scalar_one_or_none()
    if not block:
        return error_response("NOT_FOUND", "Bloqueio não encontrado", status_code=404)

    await db.delete(block)
    await db.commit()
    return success_response({"message": "Bloqueio removido com sucesso"})


@router.get("/slots/{prestador_id}")
async def get_available_slots(prestador_id: str, db: AsyncSession = Depends(get_db)):
    # Return availability minus blocks for the next 30 days
    slots_result = await db.execute(
        select(DisponibilidadePrestador)
        .join(DisponibilidadePrestador.prestador)
        .join(Prestador.usuario)
        .where(
            DisponibilidadePrestador.prestador_id == prestador_id,
            Prestador.is_ativo == True,
            Usuario.is_ativo == True,
        )
    )
    slots = slots_result.scalars().all()

    blocks_result = await db.execute(
        select(BloqueioAgenda)
        .join(BloqueioAgenda.prestador)
        .join(Prestador.usuario)
        .where(
            BloqueioAgenda.prestador_id == prestador_id,
            BloqueioAgenda.fim >= datetime.utcnow(),
            Prestador.is_ativo == True,
            Usuario.is_ativo == True,
        )
    )
    blocks = blocks_result.scalars().all()

    return success_response(
        {
            "disponibilidade": [_slot_to_dict(s) for s in slots],
            "bloqueios": [_public_block_to_dict(b) for b in blocks],
        }
    )
