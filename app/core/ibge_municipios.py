"""Municípios por UF via API pública do IBGE (com cache em memória)."""

import asyncio
import logging

import httpx

from app.core.localizacao import fold

logger = logging.getLogger(__name__)

_IBGE_MUNICIPIOS = (
    "https://servicodados.ibge.gov.br/api/v1/localidades/estados/{uf}/municipios"
)
_cache: dict[str, list[str]] = {}
_locks: dict[str, asyncio.Lock] = {}


async def municipios_por_uf(uf: str) -> list[str]:
    """Nomes oficiais dos municípios na UF, ordenados sem acento."""
    cached = _cache.get(uf)
    if cached is not None:
        return cached

    lock = _locks.setdefault(uf, asyncio.Lock())
    async with lock:
        cached = _cache.get(uf)
        if cached is not None:
            return cached

        url = _IBGE_MUNICIPIOS.format(uf=uf)
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resposta = await client.get(url)
                resposta.raise_for_status()
                dados = resposta.json()
        except (httpx.HTTPError, ValueError) as erro:
            logger.warning("Falha ao carregar municípios IBGE para %s: %s", uf, erro)
            return []

        if not isinstance(dados, list):
            return []

        por_chave: dict[str, str] = {}
        for item in dados:
            if not isinstance(item, dict):
                continue
            nome = item.get("nome")
            if not nome or not isinstance(nome, str):
                continue
            exibicao = " ".join(nome.split())
            chave = fold(exibicao)
            if chave:
                por_chave[chave] = exibicao

        ordenados = sorted(por_chave.values(), key=fold)
        _cache[uf] = ordenados
        return ordenados
