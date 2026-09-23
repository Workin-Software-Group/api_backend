"""Lista (e opcionalmente limpa) registros de verificacoes/portfolio_midias
que ainda apontam para URLs do antigo upload mock (nunca existiram em disco).

Uso:
    python scripts/cleanup_legacy_uploads.py              # apenas lista
    python scripts/cleanup_legacy_uploads.py --apply       # limpa os campos

Rode de dentro do container da API para reaproveitar o DATABASE_URL:
    docker compose exec api python scripts/cleanup_legacy_uploads.py
"""
import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select  # noqa: E402

from app.core.database import AsyncSessionLocal  # noqa: E402
from app.models.models import Verificacao, PortfolioMidia  # noqa: E402
from app.services.storage import is_legacy_mock_url  # noqa: E402


async def _find_legacy(db, model, *fields):
    result = await db.execute(select(model))
    legacy = []
    for row in result.scalars().all():
        if any(is_legacy_mock_url(getattr(row, f)) for f in fields):
            legacy.append(row)
    return legacy


async def run(apply: bool):
    async with AsyncSessionLocal() as db:
        legacy_verificacoes = await _find_legacy(db, Verificacao, "documento_url", "selfie_url")
        legacy_midias = await _find_legacy(db, PortfolioMidia, "url")

        print(f"verificacoes com URL mock: {len(legacy_verificacoes)}")
        for v in legacy_verificacoes:
            print(f"  - id={v.id} usuario_id={v.usuario_id} status={v.status}")

        print(f"portfolio_midias com URL mock: {len(legacy_midias)}")
        for m in legacy_midias:
            print(f"  - id={m.id} prestador_id={m.prestador_id} tipo={m.tipo}")

        if not apply:
            print("\nNenhuma alteração aplicada (rode com --apply para limpar os campos).")
            return

        for v in legacy_verificacoes:
            if is_legacy_mock_url(v.documento_url):
                v.documento_url = None
            if is_legacy_mock_url(v.selfie_url):
                v.selfie_url = None
        for m in legacy_midias:
            if is_legacy_mock_url(m.url):
                m.url = None

        await db.commit()
        print(f"\n{len(legacy_verificacoes)} verificacoes e {len(legacy_midias)} portfolio_midias limpas.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Aplica a limpeza (por padrão só lista)")
    args = parser.parse_args()
    asyncio.run(run(args.apply))
