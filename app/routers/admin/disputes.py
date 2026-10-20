from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_admin
from app.core.responses import error_response, success_response
from app.models.models import Chat, Disputa, Mensagem, OrdemServico, Prestador, Usuario
from app.routers.chats import _msg_to_dict, manager
from app.schemas.admin import AdminMessageRequest, DisputeAssignRequest
from app.services.admin import iso, log_admin_action, money, notify, paginate

router = APIRouter()

PREFIXO_MEDIACAO = "[Mediação Workin] "


def _disputa_dict(d: Disputa) -> dict:
    return {
        "id": d.id,
        "ordem_servico_id": d.ordem_servico_id,
        "aberto_por": d.aberto_por,
        "motivo": d.motivo,
        "status": d.status,
        "resolucao": d.resolucao,
        "percentual_cliente": money(d.percentual_cliente),
        "observacao": d.observacao,
        "responsavel_id": d.responsavel_id,
        "resolvido_por": d.resolvido_por,
        "criado_em": iso(d.criado_em),
        "resolvido_em": iso(d.resolvido_em),
    }


async def _partes(db: AsyncSession, order: OrdemServico) -> tuple[Optional[str], Optional[str]]:
    prestador_usuario_id = (
        await db.execute(select(Prestador.usuario_id).where(Prestador.id == order.prestador_id))
    ).scalar_one_or_none()
    return order.cliente_id, prestador_usuario_id


@router.get("/disputes")
async def list_all_disputes(
    status: Optional[str] = Query(None),
    responsavel_id: Optional[str] = Query(None),
    limit: int = Query(20, le=100),
    cursor: Optional[str] = Query(None),
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    query = select(Disputa)
    if status:
        query = query.where(Disputa.status == status)
    if responsavel_id:
        query = query.where(Disputa.responsavel_id == responsavel_id)
    page, meta = await paginate(db, query, Disputa.criado_em, limit, cursor)
    return success_response([_disputa_dict(d) for d in page], meta=meta)


@router.get("/disputes/{dispute_id}")
async def get_dispute(
    dispute_id: str,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    disputa = (await db.execute(select(Disputa).where(Disputa.id == dispute_id))).scalar_one_or_none()
    if not disputa:
        return error_response("NOT_FOUND", "Disputa não encontrada", status_code=404)

    order = (
        await db.execute(select(OrdemServico).where(OrdemServico.id == disputa.ordem_servico_id))
    ).scalar_one_or_none()
    chat = None
    mensagens = []
    cliente = prestador_usuario = None
    if order:
        chat = (await db.execute(select(Chat).where(Chat.ordem_servico_id == order.id))).scalar_one_or_none()
        if chat:
            # As últimas 100 mensagens costumam bastar como evidência; o histórico completo está em /chats/{id}/messages.
            recentes = (
                await db.execute(
                    select(Mensagem).where(Mensagem.chat_id == chat.id).order_by(Mensagem.criado_em.desc()).limit(100)
                )
            ).scalars().all()
            mensagens = [_msg_to_dict(m) for m in reversed(recentes)]
        cliente_id, prestador_usuario_id = await _partes(db, order)
        cliente = (await db.execute(select(Usuario).where(Usuario.id == cliente_id))).scalar_one_or_none()
        if prestador_usuario_id:
            prestador_usuario = (
                await db.execute(select(Usuario).where(Usuario.id == prestador_usuario_id))
            ).scalar_one_or_none()

    def _pessoa(u: Optional[Usuario]) -> Optional[dict]:
        return {"id": u.id, "nome": u.nome, "email": u.email, "telefone": u.telefone} if u else None

    data = _disputa_dict(disputa)
    data.update(
        {
            "ordem_servico": {
                "id": order.id,
                "codigo_os": order.codigo_os,
                "status": order.status,
                "valor_final": money(order.valor_final),
                "data_inicio": iso(order.data_inicio),
                "data_fim": iso(order.data_fim),
            }
            if order
            else None,
            "cliente": _pessoa(cliente),
            "prestador": _pessoa(prestador_usuario),
            "chat_id": chat.id if chat else None,
            "mensagens": mensagens,
        }
    )
    return success_response(data)


@router.patch("/disputes/{dispute_id}/assign")
async def assign_dispute(
    dispute_id: str,
    body: DisputeAssignRequest,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    disputa = (
        await db.execute(select(Disputa).where(Disputa.id == dispute_id).with_for_update())
    ).scalar_one_or_none()
    if not disputa:
        return error_response("NOT_FOUND", "Disputa não encontrada", status_code=404)
    if disputa.status == "FINALIZADA":
        return error_response("ALREADY_RESOLVED", "Disputa já foi resolvida", status_code=400)

    responsavel_id = body.responsavel_id or admin.id
    if responsavel_id != admin.id:
        responsavel = (await db.execute(select(Usuario).where(Usuario.id == responsavel_id))).scalar_one_or_none()
        if not responsavel or not responsavel.is_admin:
            return error_response("INVALID_ASSIGNEE", "Responsável deve ser um administrador", field="responsavel_id",
                                  status_code=400)

    antes = {"status": disputa.status, "responsavel_id": disputa.responsavel_id}
    disputa.status = "EM_ANALISE"
    disputa.responsavel_id = responsavel_id
    log_admin_action(db, admin, "disputa", disputa.id, "ADMIN_DISPUTA_ATRIBUIDA", None,
                     antes, {"status": disputa.status, "responsavel_id": responsavel_id})

    order = (
        await db.execute(select(OrdemServico).where(OrdemServico.id == disputa.ordem_servico_id))
    ).scalar_one_or_none()
    if order and antes["status"] == "ABERTA":
        for usuario_id in await _partes(db, order):
            notify(db, usuario_id, "Sua disputa está em análise", f"OS {order.codigo_os}", "disputa", disputa.id)
    await db.commit()
    return success_response(_disputa_dict(disputa))


@router.post("/disputes/{dispute_id}/messages", status_code=201)
async def send_mediation_message(
    dispute_id: str,
    body: AdminMessageRequest,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Mensagem do mediador no chat da OS em disputa (visível para cliente e prestador)."""
    disputa = (await db.execute(select(Disputa).where(Disputa.id == dispute_id))).scalar_one_or_none()
    if not disputa:
        return error_response("NOT_FOUND", "Disputa não encontrada", status_code=404)
    if disputa.status == "FINALIZADA":
        return error_response("ALREADY_RESOLVED", "Disputa já foi resolvida", status_code=400)

    order = (
        await db.execute(select(OrdemServico).where(OrdemServico.id == disputa.ordem_servico_id))
    ).scalar_one_or_none()
    if not order:
        return error_response("NOT_FOUND", "Ordem de serviço não encontrada", status_code=404)

    chat = (await db.execute(select(Chat).where(Chat.ordem_servico_id == order.id))).scalar_one_or_none()
    if chat is None:
        chat = Chat(ordem_servico_id=order.id)
        db.add(chat)
        await db.flush()

    msg = Mensagem(chat_id=chat.id, remetente_id=admin.id, mensagem=PREFIXO_MEDIACAO + body.mensagem)
    db.add(msg)
    log_admin_action(db, admin, "disputa", disputa.id, "ADMIN_DISPUTA_MENSAGEM", None,
                     extra={"chat_id": chat.id})
    for usuario_id in await _partes(db, order):
        notify(db, usuario_id, "Nova mensagem da mediação", body.mensagem[:200], "disputa", disputa.id,
               tipo="NOVA_MENSAGEM")
    await db.commit()
    await db.refresh(msg)

    data = _msg_to_dict(msg)
    await manager.broadcast(chat.id, data)
    return success_response(data, status_code=201)
