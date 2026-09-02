import re
import json
from fastapi import APIRouter, Depends, Query, WebSocket, WebSocketDisconnect
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from typing import Optional
from datetime import datetime, timezone
from app.core.database import get_db, AsyncSessionLocal
from app.core.dependencies import get_current_user, is_session_active, is_token_blacklisted
from app.core.security import decode_token
from app.models.models import Usuario, Prestador, OrdemServico, Chat, Mensagem
from app.schemas.chats import SendMessageRequest
from app.core.responses import success_response, error_response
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


def _check_fraud(text: str) -> bool:
    for pattern in ANTI_FRAUD_PATTERNS:
        if pattern.search(text):
            return True
    return False


def _msg_to_dict(m: Mensagem) -> dict:
    return {
        "id": m.id,
        "remetente_id": m.remetente_id,
        "mensagem": m.mensagem,
        "visualizada": m.visualizada,
        "criado_em": m.criado_em.isoformat() if m.criado_em else None,
    }


def _chat_to_dict(c: Chat) -> dict:
    return {
        "id": c.id,
        "ordem_servico_id": c.ordem_servico_id,
        "criado_em": c.criado_em.isoformat() if c.criado_em else None,
    }


async def _check_chat_access(chat: Chat, user: Usuario, db: AsyncSession) -> bool:
    order_result = await db.execute(select(OrdemServico).where(OrdemServico.id == chat.ordem_servico_id))
    order = order_result.scalar_one_or_none()
    if not order:
        return False
    pres_result = await db.execute(select(Prestador).where(Prestador.usuario_id == user.id))
    prestador = pres_result.scalar_one_or_none()
    return order.cliente_id == user.id or (prestador and order.prestador_id == prestador.id)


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

    query = select(Chat).where(Chat.ordem_servico_id.in_(order_query))
    if cursor:
        query = query.where(Chat.criado_em < cursor)
    query = query.order_by(Chat.criado_em.desc()).limit(limit + 1)

    result = await db.execute(query)
    items = result.scalars().all()
    has_more = len(items) > limit
    page = items[:limit]
    next_cursor = page[-1].criado_em.isoformat() if has_more and page else None

    return success_response(
        [_chat_to_dict(c) for c in page],
        meta={"has_more": has_more, "next_cursor": next_cursor},
    )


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
    await db.commit()
    await db.refresh(msg)
    return success_response(_msg_to_dict(msg), status_code=201)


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

    await db.commit()
    return success_response({"message": "Mensagens marcadas como lidas"})


# WebSocket connection manager
class ConnectionManager:
    def __init__(self):
        self.active_connections: dict[str, list[WebSocket]] = {}

    async def connect(self, chat_id: str, websocket: WebSocket):
        await websocket.accept()
        if chat_id not in self.active_connections:
            self.active_connections[chat_id] = []
        self.active_connections[chat_id].append(websocket)

    def disconnect(self, chat_id: str, websocket: WebSocket):
        if chat_id in self.active_connections:
            self.active_connections[chat_id].remove(websocket)

    async def broadcast(self, chat_id: str, message: dict):
        if chat_id in self.active_connections:
            for conn in self.active_connections[chat_id]:
                try:
                    await conn.send_json(message)
                except Exception:
                    pass


manager = ConnectionManager()


def _websocket_token(websocket: WebSocket) -> str | None:
    authorization = websocket.headers.get("authorization", "")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() == "bearer" and token:
        return token

    # Browsers cannot set Authorization during the WebSocket handshake. They may
    # pass `bearer.<JWT>` as a WebSocket subprotocol without placing it in the URL.
    protocols = websocket.headers.get("sec-websocket-protocol", "").split(",")
    for protocol in protocols:
        protocol = protocol.strip()
        if protocol.startswith("bearer.") and len(protocol) > len("bearer."):
            return protocol[len("bearer."):]
    return None


@router.websocket("/ws/chats/{chat_id}")
async def websocket_chat(chat_id: str, websocket: WebSocket):
    token = _websocket_token(websocket)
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
        session_id = payload.get("sid")
        if not user_id or not session_id:
            await websocket.close(code=4001)
            return
    except JWTError:
        await websocket.close(code=4001)
        return

    async with AsyncSessionLocal() as db:
        if await is_token_blacklisted(token) or not await is_session_active(user_id, session_id):
            await websocket.close(code=4001)
            return

        user_result = await db.execute(
            select(Usuario).where(Usuario.id == user_id, Usuario.is_ativo == True)
        )
        user = user_result.scalar_one_or_none()
        if not user:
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

            if not isinstance(text, str) or not text or len(text) > 4_000 or _check_fraud(text):
                await websocket.send_json({"error": "Mensagem inválida ou contém dados suspeitos"})
                continue

            async with AsyncSessionLocal() as db:
                msg = Mensagem(
                    chat_id=chat_id,
                    remetente_id=user_id,
                    mensagem=text,
                )
                db.add(msg)
                await db.commit()
                await db.refresh(msg)

                await manager.broadcast(chat_id, _msg_to_dict(msg))

    except WebSocketDisconnect:
        manager.disconnect(chat_id, websocket)
