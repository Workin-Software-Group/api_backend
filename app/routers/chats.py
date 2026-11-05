import re
import json
from fastapi import APIRouter, Depends, Query, WebSocket, WebSocketDisconnect
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from typing import Optional
from datetime import datetime, timezone
from app.core.database import get_db, AsyncSessionLocal
from app.core.dependencies import get_current_user, is_session_revoked, is_token_blacklisted
from app.core.security import decode_token
from app.models.models import Usuario, Prestador, OrdemServico, Chat, Mensagem, Notificacao, LogAtividade
from app.schemas.chats import SendMessageRequest
from app.core.responses import success_response, error_response
from app.services.chat_realtime import manager
from app.services.notifications import notify, prestador_usuario_id
from jose import JWTError

router = APIRouter()

# Anti-fraud patterns: detect PIX keys, phone numbers, external links
ANTI_FRAUD_PATTERNS = [
    re.compile(r'\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b'),           # CPF
    re.compile(r'\b\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}\b'),     # CNPJ
    re.compile(r'\b(?:\+55\s?)?\(?\d{2}\)?\s?\d{4,5}-?\d{4}\b'), # Phone
    re.compile(r'(?:https?://|www\.)\S+', re.IGNORECASE),         # URLs
    re.compile(r'\bpix\b.*\b(chave|key|transfere|manda)\b', re.IGNORECASE),  # PIX mention
    re.compile(r'\b[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}\b'),  # Email
]


ACAO_MENSAGEM_BLOQUEADA = "CHAT_MENSAGEM_BLOQUEADA"


def _check_fraud(text: str) -> bool:
    for pattern in ANTI_FRAUD_PATTERNS:
        if pattern.search(text):
            return True
    return False


def _log_blocked_message(db: AsyncSession, chat_id: str, remetente_id: str, text: str, canal: str) -> None:
    """Guarda a tentativa bloqueada para revisão do admin (GET /admin/chats/flagged)."""
    db.add(
        LogAtividade(
            usuario_id=remetente_id,
            entidade="chat",
            entidade_id=chat_id,
            acao=ACAO_MENSAGEM_BLOQUEADA,
            dados={"mensagem": text[:4000], "canal": canal},
        )
    )


def _msg_to_dict(m: Mensagem) -> dict:
    return {
        "id": m.id,
        "remetente_id": m.remetente_id,
        "mensagem": m.mensagem,
        "visualizada": m.visualizada,
        "criado_em": m.criado_em.isoformat() if m.criado_em else None,
    }


def _chat_to_dict(c: Chat, current_user: Usuario) -> dict:
    order = c.ordem_servico
    other_user = None
    if order:
        if order.cliente_id == current_user.id:
            other_user = order.prestador.usuario if order.prestador else None
        else:
            other_user = order.cliente

    messages = sorted(
        c.mensagens,
        key=lambda message: message.criado_em or datetime.min,
    )
    last_message = messages[-1] if messages else None
    unread_count = sum(
        1
        for message in messages
        if message.remetente_id != current_user.id and not message.visualizada
    )

    return {
        "id": c.id,
        "ordem_servico_id": c.ordem_servico_id,
        "codigo_os": order.codigo_os if order else None,
        "outro_nome": other_user.nome if other_user else "Usuário",
        "outra_foto": other_user.foto_perfil if other_user else None,
        "ultima_mensagem": last_message.mensagem if last_message else None,
        "ultima_mensagem_em": (
            last_message.criado_em.isoformat()
            if last_message and last_message.criado_em
            else None
        ),
        "unread_count": unread_count,
        "criado_em": c.criado_em.isoformat() if c.criado_em else None,
    }


def _chat_query():
    return select(Chat).options(
        selectinload(Chat.mensagens),
        selectinload(Chat.ordem_servico).selectinload(OrdemServico.cliente),
        selectinload(Chat.ordem_servico)
        .selectinload(OrdemServico.prestador)
        .selectinload(Prestador.usuario),
    )


async def _check_chat_access(chat: Chat, user: Usuario, db: AsyncSession) -> bool:
    order_result = await db.execute(select(OrdemServico).where(OrdemServico.id == chat.ordem_servico_id))
    order = order_result.scalar_one_or_none()
    if not order:
        return False
    pres_result = await db.execute(select(Prestador).where(Prestador.usuario_id == user.id))
    prestador = pres_result.scalar_one_or_none()
    return order.cliente_id == user.id or (prestador and order.prestador_id == prestador.id)


async def _notify_new_message(db: AsyncSession, chat_id: str, remetente_id: str, texto: str):
    order = await db.scalar(
        select(OrdemServico).join(Chat, Chat.ordem_servico_id == OrdemServico.id).where(Chat.id == chat_id)
    )
    if not order:
        return
    prestador_uid = await prestador_usuario_id(db, order.prestador_id)
    if remetente_id == order.cliente_id:
        destinatario, entidade = prestador_uid, "chat_prestador"
    else:
        destinatario, entidade = order.cliente_id, "chat_cliente"

    # Uma notificação não lida por conversa: evita uma por mensagem.
    pendente = await db.scalar(
        select(Notificacao.id).where(
            Notificacao.usuario_id == destinatario,
            Notificacao.tipo == "NOVA_MENSAGEM",
            Notificacao.entidade_id == chat_id,
            Notificacao.lida == False,
        ).limit(1)
    )
    if pendente:
        return
    remetente = await db.scalar(select(Usuario.nome).where(Usuario.id == remetente_id))
    notify(
        db, destinatario, "NOVA_MENSAGEM", f"Nova mensagem de {remetente or 'Usuário'}",
        texto[:120], entidade, chat_id,
    )


@router.get("/chats")
async def list_chats(
    limit: int = Query(20, le=100),
    cursor: Optional[str] = Query(None),
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    pres_result = await db.execute(select(Prestador).where(Prestador.usuario_id == current_user.id))
    prestador = pres_result.scalar_one_or_none()

    # Get orders for this user
    if prestador:
        order_query = select(OrdemServico.id).where(
            (OrdemServico.cliente_id == current_user.id) | (OrdemServico.prestador_id == prestador.id)
        )
    else:
        order_query = select(OrdemServico.id).where(OrdemServico.cliente_id == current_user.id)

    query = _chat_query().where(Chat.ordem_servico_id.in_(order_query))
    if cursor:
        query = query.where(Chat.criado_em < cursor)
    query = query.order_by(Chat.criado_em.desc()).limit(limit + 1)

    result = await db.execute(query)
    items = result.scalars().all()
    has_more = len(items) > limit
    page = items[:limit]
    next_cursor = page[-1].criado_em.isoformat() if has_more and page else None

    return success_response(
        [_chat_to_dict(c, current_user) for c in page],
        meta={"has_more": has_more, "next_cursor": next_cursor},
    )


@router.get("/chats/{chat_id}")
async def get_chat(
    chat_id: str,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    chat_result = await db.execute(_chat_query().where(Chat.id == chat_id))
    chat = chat_result.scalar_one_or_none()
    if not chat:
        return error_response("NOT_FOUND", "Chat não encontrado", status_code=404)

    if not await _check_chat_access(chat, current_user, db):
        return error_response("FORBIDDEN", "Acesso negado", status_code=403)

    return success_response(_chat_to_dict(chat, current_user))


@router.get("/chats/{chat_id}/messages")
async def get_messages(
    chat_id: str,
    limit: int = Query(50, le=200),
    cursor: Optional[str] = Query(None),
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    chat_result = await db.execute(select(Chat).where(Chat.id == chat_id))
    chat = chat_result.scalar_one_or_none()
    if not chat:
        return error_response("NOT_FOUND", "Chat não encontrado", status_code=404)

    if not await _check_chat_access(chat, current_user, db):
        return error_response("FORBIDDEN", "Acesso negado", status_code=403)

    query = select(Mensagem).where(Mensagem.chat_id == chat_id)
    if cursor:
        query = query.where(Mensagem.criado_em < cursor)
    query = query.order_by(Mensagem.criado_em.desc()).limit(limit + 1)

    result = await db.execute(query)
    items = result.scalars().all()
    has_more = len(items) > limit
    page = items[:limit]
    next_cursor = page[-1].criado_em.isoformat() if has_more and page else None

    return success_response(
        [_msg_to_dict(m) for m in reversed(page)],
        meta={"has_more": has_more, "next_cursor": next_cursor},
    )


@router.post("/chats/{chat_id}/messages", status_code=201)
async def send_message(
    chat_id: str,
    body: SendMessageRequest,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    chat_result = await db.execute(select(Chat).where(Chat.id == chat_id))
    chat = chat_result.scalar_one_or_none()
    if not chat:
        return error_response("NOT_FOUND", "Chat não encontrado", status_code=404)

    if not await _check_chat_access(chat, current_user, db):
        return error_response("FORBIDDEN", "Acesso negado", status_code=403)

    if _check_fraud(body.mensagem):
        _log_blocked_message(db, chat_id, current_user.id, body.mensagem, "REST")
        await db.commit()
        return error_response(
            "FRAUD_DETECTED",
            "Mensagem contém informações de contato externo ou dados suspeitos",
            status_code=400,
        )

    msg = Mensagem(
        chat_id=chat_id,
        remetente_id=current_user.id,
        mensagem=body.mensagem,
    )
    db.add(msg)
    await _notify_new_message(db, chat_id, current_user.id, body.mensagem)
    await db.commit()
    await db.refresh(msg)
    data = _msg_to_dict(msg)
    await manager.broadcast(chat_id, data)
    return success_response(data, status_code=201)


@router.patch("/chats/{chat_id}/read")
async def mark_as_read(
    chat_id: str,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    chat_result = await db.execute(select(Chat).where(Chat.id == chat_id))
    chat = chat_result.scalar_one_or_none()
    if not chat:
        return error_response("NOT_FOUND", "Chat não encontrado", status_code=404)

    if not await _check_chat_access(chat, current_user, db):
        return error_response("FORBIDDEN", "Acesso negado", status_code=403)

    # Mark all messages not from current user as read
    msgs_result = await db.execute(
        select(Mensagem).where(
            Mensagem.chat_id == chat_id,
            Mensagem.remetente_id != current_user.id,
            Mensagem.visualizada == False,
        )
    )
    for msg in msgs_result.scalars().all():
        msg.visualizada = True

    notifs = await db.scalars(
        select(Notificacao).where(
            Notificacao.usuario_id == current_user.id,
            Notificacao.tipo == "NOVA_MENSAGEM",
            Notificacao.entidade_id == chat_id,
            Notificacao.lida == False,
        )
    )
    for notif in notifs.all():
        notif.lida = True

    await db.commit()
    return success_response({"message": "Mensagens marcadas como lidas"})


def _ws_token(websocket: WebSocket, query_token: Optional[str]) -> Optional[str]:
    # Cabeçalho é o caminho certo: token na URL vai parar nos logs. A URL fica para versões antigas do app.
    header = websocket.headers.get("authorization", "")
    return header[7:] if header.lower().startswith("bearer ") else query_token


async def _ws_session_allowed(db: AsyncSession, token: str, user_id: str, issued_at: Optional[int]) -> bool:
    if await is_token_blacklisted(token) or await is_session_revoked(user_id, issued_at):
        return False
    return bool(await db.scalar(select(Usuario.is_ativo).where(Usuario.id == user_id)))


@router.websocket("/ws/chats/{chat_id}")
async def websocket_chat(chat_id: str, websocket: WebSocket, token: str = None):
    token = _ws_token(websocket, token)
    if not token:
        await websocket.close(code=4001)
        return

    try:
        from app.core.security import decode_token as dt
        payload = dt(token)
        if payload.get("type") != "access":
            await websocket.close(code=4001)
            return
        user_id = payload.get("sub")
        issued_at = payload.get("iat")
    except JWTError:
        await websocket.close(code=4001)
        return

    async with AsyncSessionLocal() as db:
        user_result = await db.execute(select(Usuario).where(Usuario.id == user_id))
        user = user_result.scalar_one_or_none()
        if not user or not await _ws_session_allowed(db, token, user_id, issued_at):
            await websocket.close(code=4003)
            return

        chat_result = await db.execute(select(Chat).where(Chat.id == chat_id))
        chat = chat_result.scalar_one_or_none()
        if not chat or not await _check_chat_access(chat, user, db):
            await websocket.close(code=4003)
            return

    await manager.connect(chat_id, websocket)
    try:
        while True:
            data = await websocket.receive_text()
            try:
                msg_data = json.loads(data)
                text = msg_data.get("mensagem", "")
            except (json.JSONDecodeError, KeyError):
                continue

            # A conexão pode durar horas: conta bloqueada ou sessão revogada para de enviar na hora.
            async with AsyncSessionLocal() as db:
                if not await _ws_session_allowed(db, token, user_id, issued_at):
                    manager.disconnect(chat_id, websocket)
                    await websocket.close(code=4003)
                    return

            if not text or _check_fraud(text):
                if text:
                    async with AsyncSessionLocal() as db:
                        _log_blocked_message(db, chat_id, user_id, text, "WEBSOCKET")
                        await db.commit()
                await websocket.send_json({"error": "Mensagem inválida ou contém dados suspeitos"})
                continue

            async with AsyncSessionLocal() as db:
                msg = Mensagem(
                    chat_id=chat_id,
                    remetente_id=user_id,
                    mensagem=text,
                )
                db.add(msg)
                await _notify_new_message(db, chat_id, user_id, text)
                await db.commit()
                await db.refresh(msg)

                await manager.broadcast(chat_id, _msg_to_dict(msg))

    except (WebSocketDisconnect, RuntimeError):
        manager.disconnect(chat_id, websocket)
