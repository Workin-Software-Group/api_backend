from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.core.ibge_municipios import municipios_por_uf
from app.core.localizacao import (
    NOME_UF,
    escolher_endereco_principal,
    coluna_comparavel,
    fold,
    normalizar_uf,
)
from app.core.responses import error_response, success_response
from app.models.models import Endereco, Usuario

router = APIRouter()


def _exibir(cidade: str) -> str:
    return " ".join(cidade.split())


def _preferir(atual: str, novo: str) -> str:
    if any(caractere.islower() for caractere in novo) and not any(
        caractere.islower() for caractere in atual
    ):
        return novo
    return atual


@router.get("/cities")
async def list_cities(
    estado: str = Query(..., min_length=1),
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    uf = normalizar_uf(estado)
    if uf is None:
        return error_response("INVALID_STATE", "Estado inválido", field="estado", status_code=400)

    cidades: dict[str, str] = {}
    for nome in await municipios_por_uf(uf):
        exibicao = _exibir(nome)
        chave = fold(exibicao)
        if chave:
            cidades[chave] = exibicao

    resultado = await db.scalars(
        select(Endereco.cidade).where(
            coluna_comparavel(Endereco.estado).in_([uf, NOME_UF[uf]])
        )
    )
    for cidade in resultado.all():
        if not cidade:
            continue
        exibicao = _exibir(cidade)
        chave = fold(exibicao)
        if not chave:
            continue
        atual = cidades.get(chave)
        cidades[chave] = exibicao if atual is None else _preferir(atual, exibicao)

    enderecos = await db.scalars(
        select(Endereco).where(Endereco.usuario_id == current_user.id)
    )
    principal = escolher_endereco_principal(enderecos.all())
    if (
        principal
        and principal.cidade
        and normalizar_uf(principal.estado) == uf
    ):
        exibicao = _exibir(principal.cidade)
        chave = fold(exibicao)
        if chave:
            cidades.setdefault(chave, exibicao)

    return success_response(sorted(cidades.values(), key=fold))
