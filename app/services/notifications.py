from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import Notificacao, Prestador
from app.services.push import enfileirar


def notify(
    db: AsyncSession,
    usuario_id: str | None,
    tipo: str,
    titulo: str,
    corpo: str,
    entidade: str | None = None,
    entidade_id: str | None = None,
) -> None:
    """Adiciona a notificação à sessão: é gravada no mesmo commit da ação.

    `entidade` diz ao app para onde navegar (ex.: `ordem_prestador`, `chat_cliente`).
    """
    if not usuario_id:
        return
    db.add(
        Notificacao(
            usuario_id=usuario_id,
            tipo=tipo,
            titulo=titulo,
            corpo=corpo,
            entidade=entidade,
            entidade_id=entidade_id,
            lida=False,
        )
    )
    enfileirar(db, usuario_id, titulo, corpo, {"tipo": tipo, "entidade": entidade, "entidade_id": entidade_id})


async def prestador_usuario_id(db: AsyncSession, prestador_id: str | None) -> str | None:
    if not prestador_id:
        return None
    return await db.scalar(select(Prestador.usuario_id).where(Prestador.id == prestador_id))
