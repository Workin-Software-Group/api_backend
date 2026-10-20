from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import Avaliacao, OrdemServico, Prestador


async def recalcular_avaliacao_prestador(db: AsyncSession, prestador: Prestador) -> None:
    """Recalcula média e total de avaliações do prestador. Exige o prestador travado (FOR UPDATE)."""
    await db.flush()
    resumo = await db.execute(
        select(func.avg(Avaliacao.nota), func.count(Avaliacao.id))
        .join(OrdemServico, OrdemServico.id == Avaliacao.ordem_servico_id)
        .where(
            OrdemServico.prestador_id == prestador.id,
            Avaliacao.tipo_avaliacao == "CLIENTE_AVALIA_PRESTADOR",
        )
    )
    media, total = resumo.one()
    prestador.avaliacao = round(media, 2) if media is not None else 0
    prestador.total_avaliacoes = total
