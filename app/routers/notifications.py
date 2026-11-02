from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, delete
from pydantic import BaseModel, Field
from typing import Optional
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.models import Usuario, Notificacao, DispositivoPush
from app.core.responses import success_response, error_response

router = APIRouter()


class DeviceRequest(BaseModel):
    token: str = Field(min_length=20, max_length=512)
    plataforma: Optional[str] = Field(default=None, max_length=20)


@router.post("/devices", status_code=204)
async def register_device(
    body: DeviceRequest,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Idempotente. Se o token já era de outra conta (aparelho compartilhado), passa para esta."""
    d = await db.scalar(select(DispositivoPush).where(DispositivoPush.token == body.token))
    if d:
        d.usuario_id, d.plataforma = current_user.id, body.plataforma
    else:
        db.add(DispositivoPush(usuario_id=current_user.id, token=body.token, plataforma=body.plataforma))
    await db.commit()


@router.delete("/devices", status_code=204)
async def unregister_device(
    token: str = Query(..., max_length=512),
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await db.execute(
        delete(DispositivoPush).where(DispositivoPush.token == token, DispositivoPush.usuario_id == current_user.id)
    )
    await db.commit()


def _notif_to_dict(n: Notificacao) -> dict:
    return {
        "id": n.id,
        "titulo": n.titulo,
        "corpo": n.corpo,
        "tipo": n.tipo,
        "lida": n.lida,
        "entidade": n.entidade,
        "entidade_id": str(n.entidade_id) if n.entidade_id else None,
        "criado_em": n.criado_em.isoformat() if n.criado_em else None,
    }


@router.get("")
async def list_notifications(
    lida: Optional[bool] = Query(None),
    limit: int = Query(20, le=100),
    cursor: Optional[str] = Query(None),
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    query = select(Notificacao).where(Notificacao.usuario_id == current_user.id)
    if lida is not None:
        query = query.where(Notificacao.lida == lida)
    if cursor:
        query = query.where(Notificacao.criado_em < cursor)
    query = query.order_by(Notificacao.criado_em.desc()).limit(limit + 1)

    result = await db.execute(query)
    items = result.scalars().all()
    has_more = len(items) > limit
    page = items[:limit]
    next_cursor = page[-1].criado_em.isoformat() if has_more and page else None

    return success_response(
        [_notif_to_dict(n) for n in page],
        meta={"has_more": has_more, "next_cursor": next_cursor},
    )


@router.patch("/{notification_id}/read")
async def mark_notification_read(
    notification_id: str,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Notificacao).where(
            Notificacao.id == notification_id, Notificacao.usuario_id == current_user.id
        )
    )
    notif = result.scalar_one_or_none()
    if not notif:
        return error_response("NOT_FOUND", "Notificação não encontrada", status_code=404)

    notif.lida = True
    await db.commit()
    return success_response(_notif_to_dict(notif))


@router.patch("/read-all")
async def mark_all_read(
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Notificacao).where(
            Notificacao.usuario_id == current_user.id, Notificacao.lida == False
        )
    )
    for notif in result.scalars().all():
        notif.lida = True

    await db.commit()
    return success_response({"message": "Todas as notificações marcadas como lidas"})


@router.delete("/{notification_id}")
async def delete_notification(
    notification_id: str,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Notificacao).where(
            Notificacao.id == notification_id, Notificacao.usuario_id == current_user.id
        )
    )
    notif = result.scalar_one_or_none()
    if not notif:
        return error_response("NOT_FOUND", "Notificação não encontrada", status_code=404)

    await db.delete(notif)
    await db.commit()
    return success_response({"message": "Notificação removida com sucesso"})
