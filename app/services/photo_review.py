"""Moderação posterior das fotos publicadas pelo usuário (foto de perfil e capa do prestador).

A foto troca na hora — o app não muda. Cada troca entra em `revisoes_foto` como PENDENTE para o
Gestor revisar; recusar remove a foto e avisa o usuário (rotas em routers/admin/moderation.py).
"""
from typing import Optional

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import RevisaoFoto

TIPO_PERFIL = "PERFIL"
TIPO_CAPA = "CAPA"


async def registrar_troca(
    db: AsyncSession,
    usuario_id: str,
    tipo: str,
    foto_nova: Optional[str],
    prestador_id: Optional[str] = None,
) -> None:
    """Chame na mesma transação que grava a foto nova.

    Revisões ainda pendentes do mesmo usuário e tipo viram SUBSTITUIDA: aquela foto já saiu do
    perfil, não há o que revisar. Remover a foto (valor vazio) só encerra as pendentes.
    """
    await db.execute(
        update(RevisaoFoto)
        .where(
            RevisaoFoto.usuario_id == usuario_id,
            RevisaoFoto.tipo == tipo,
            RevisaoFoto.status == "PENDENTE",
        )
        .values(status="SUBSTITUIDA")
    )
    if foto_nova:
        db.add(RevisaoFoto(usuario_id=usuario_id, prestador_id=prestador_id, tipo=tipo, foto=foto_nova))
