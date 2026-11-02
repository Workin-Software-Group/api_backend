"""Push via Firebase Cloud Messaging.

`notify()` enfileira o push na sessão; ele só sai depois do commit (rollback descarta), numa thread
própria com NullPool: funciona tanto na API quanto nas tarefas Celery (cada uma com seu event loop).
Falha de push nunca afeta a ação de negócio. Sem credenciais Firebase, tudo isto é no-op.
"""
import asyncio
import json
import logging
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import delete, event, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import settings
from app.models.models import DispositivoPush

logger = logging.getLogger(__name__)

_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="push")
_engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
_Session = async_sessionmaker(_engine, class_=AsyncSession, expire_on_commit=False)
_app = None


def habilitado() -> bool:
    return bool(settings.FIREBASE_CREDENTIALS_FILE or settings.FIREBASE_CREDENTIALS_JSON)


def _firebase():
    global _app
    if _app is None:
        import firebase_admin
        from firebase_admin import credentials

        cred = (
            credentials.Certificate(json.loads(settings.FIREBASE_CREDENTIALS_JSON))
            if settings.FIREBASE_CREDENTIALS_JSON
            else credentials.Certificate(settings.FIREBASE_CREDENTIALS_FILE)
        )
        _app = firebase_admin.initialize_app(cred)
    return _app


async def _enviar(usuario_id: str, titulo: str, corpo: str, data: dict) -> None:
    from firebase_admin import messaging

    async with _Session() as db:
        tokens = list(await db.scalars(select(DispositivoPush.token).where(DispositivoPush.usuario_id == usuario_id)))
        if not tokens:
            return
        msgs = [
            messaging.Message(
                token=t,
                notification=messaging.Notification(title=titulo, body=corpo),
                data={k: str(v) for k, v in data.items() if v is not None},  # FCM só aceita strings
                android=messaging.AndroidConfig(priority="high"),
            )
            for t in tokens
        ]
        resp = await asyncio.to_thread(messaging.send_each, msgs, app=_firebase())
        mortos = [
            t
            for t, r in zip(tokens, resp.responses)
            if not r.success and isinstance(r.exception, (messaging.UnregisteredError, messaging.SenderIdMismatchError))
        ]
        if mortos:  # app desinstalado / token expirado
            await db.execute(delete(DispositivoPush).where(DispositivoPush.token.in_(mortos)))
            await db.commit()


def _worker(usuario_id: str, titulo: str, corpo: str, data: dict) -> None:
    try:
        asyncio.run(_enviar(usuario_id, titulo, corpo, data))
    except Exception:
        logger.exception("[Push] falha ao enviar para o usuário %s", usuario_id)


def _depois_do_commit(session) -> None:
    for item in session.info.pop("push_pendentes", []):
        _executor.submit(_worker, *item)


def _descartar(session) -> None:
    session.info.pop("push_pendentes", None)


def enfileirar(db: AsyncSession, usuario_id: str, titulo: str, corpo: str, data: dict) -> None:
    if not habilitado():
        return
    s = db.sync_session
    if "push_pendentes" not in s.info:
        s.info["push_pendentes"] = []
    if not s.info.get("push_listeners"):
        s.info["push_listeners"] = True
        event.listen(s, "after_commit", _depois_do_commit)
        event.listen(s, "after_rollback", _descartar)
    s.info["push_pendentes"].append((usuario_id, titulo, corpo, data))
