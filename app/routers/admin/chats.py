from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_admin
from app.core.responses import error_response, success_response
from app.models.models import Chat, LogAtividade, Mensagem, Usuario
from app.routers.chats import ACAO_MENSAGEM_BLOQUEADA, _msg_to_dict, manager
from app.services.admin import iso, log_admin_action, paginate

router = APIRouter()

TEXTO_REMOVIDA = "[Mensagem removida pela moderação]"


@router.get("/chats/flagged")
async def list_flagged_messages(
    usuario_id: Optional[str] = Query(None, description="Remetente da mensagem bloqueada"),
    chat_id: Optional[str] = Query(None),
    limit: int = Query(20, le=100),
    cursor: Optional[str] = Query(None),
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Mensagens barradas pelo filtro anti-fraude (PIX, telefone, links etc.)."""
    query = select(LogAtividade).where(LogAtividade.acao == ACAO_MENSAGEM_BLOQUEADA)
    if usuario_id:
        query = query.where(LogAtividade.usuario_id == usuario_id)
    if chat_id:
        query = query.where(LogAtividade.entidade_id == chat_id)
    page, meta = await paginate(db, query, LogAtividade.criado_em, limit, cursor)
    return success_response(
        [
            {
                "id": log.id,
                "chat_id": log.entidade_id,
                "remetente_id": log.usuario_id,
                "mensagem": (log.dados or {}).get("mensagem"),
                "canal": (log.dados or {}).get("canal"),
                "criado_em": iso(log.criado_em),
            }
            for log in page
        ],
        meta=meta,
    )


@router.get("/chats/{chat_id}/messages")
async def get_chat_messages(
    chat_id: str,
    limit: int = Query(50, le=200),
    cursor: Optional[str] = Query(None),
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    chat = (await db.execute(select(Chat).where(Chat.id == chat_id))).scalar_one_or_none()
    if not chat:
        return error_response("NOT_FOUND", "Chat não encontrado", status_code=404)

    query = select(Mensagem).where(Mensagem.chat_id == chat_id)
    page, meta = await paginate(db, query, Mensagem.criado_em, limit, cursor)

    # Ler conversa privada é acesso sensível: fica registrado.
    log_admin_action(db, admin, "chat", chat.id, "ADMIN_CHAT_VISUALIZADO", None,
                     extra={"ordem_servico_id": chat.ordem_servico_id, "mensagens": len(page)})
    await db.commit()
    return success_response(
        {"chat_id": chat.id, "ordem_servico_id": chat.ordem_servico_id,
         "mensagens": [_msg_to_dict(m) for m in reversed(page)]},
        meta=meta,
    )


@router.delete("/messages/{message_id}")
async def remove_message(
    message_id: str,
    motivo: str = Query(..., min_length=3, max_length=1000),
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    """Oculta o conteúdo da mensagem. O texto original fica preservado no log de auditoria."""
    msg = (await db.execute(select(Mensagem).where(Mensagem.id == message_id).with_for_update())).scalar_one_or_none()
    if not msg:
        return error_response("NOT_FOUND", "Mensagem não encontrada", status_code=404)
    if msg.mensagem == TEXTO_REMOVIDA:
        return error_response("ALREADY_REMOVED", "Mensagem já removida", status_code=400)

    original = msg.mensagem
    msg.mensagem = TEXTO_REMOVIDA
    log_admin_action(db, admin, "mensagem", msg.id, "ADMIN_MENSAGEM_REMOVIDA", motivo,
                     {"mensagem": original}, {"mensagem": TEXTO_REMOVIDA},
                     {"chat_id": msg.chat_id, "remetente_id": msg.remetente_id})
    await db.commit()

    data = _msg_to_dict(msg)
    await manager.broadcast(msg.chat_id, {**data, "removida": True})
    return success_response(data)
