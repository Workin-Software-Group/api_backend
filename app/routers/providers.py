from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from typing import Optional
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.models import Usuario, Prestador, Servico
from app.schemas.providers import UpdateProviderRequest
from app.core.responses import success_response, error_response

router = APIRouter()


def _prestador_to_dict(p: Prestador) -> dict:
    usuario = p.usuario
    enderecos = sorted(
        usuario.enderecos if usuario else [],
        key=lambda e: e.criado_em.isoformat() if e.criado_em else "",
        reverse=True,
    )
    endereco = next(
        (e for e in enderecos if e.latitude is not None and e.longitude is not None),
        enderecos[0] if enderecos else None,
    )
    servicos_ativos = [s for s in p.servicos if s.is_ativo]
    categorias = []
    for servico in servicos_ativos:
        if servico.categoria and servico.categoria.nome not in categorias:
            categorias.append(servico.categoria.nome)
    precos = [float(s.preco_base) for s in servicos_ativos if s.preco_base is not None]

    return {
        "id": p.id,
        "usuario_id": p.usuario_id,
        "usuario": {
            "id": usuario.id,
            "nome": usuario.nome,
            "foto_perfil": usuario.foto_perfil,
            "is_verificado": usuario.is_verificado,
        } if usuario else None,
        "nome": usuario.nome if usuario else None,
        "foto_perfil": usuario.foto_perfil if usuario else None,
        "descricao": p.descricao,
        "avaliacao": float(p.avaliacao) if p.avaliacao else 0,
        "total_avaliacoes": p.total_avaliacoes,
        "total_servicos": p.total_servicos,
        "taxa_cancelamento": float(p.taxa_cancelamento) if p.taxa_cancelamento else 0,
        "tempo_resposta_minutos": p.tempo_resposta_minutos,
        "is_ativo": p.is_ativo,
        "cidade": endereco.cidade if endereco else None,
        "latitude": float(endereco.latitude) if endereco and endereco.latitude is not None else None,
        "longitude": float(endereco.longitude) if endereco and endereco.longitude is not None else None,
        "preco_from": min(precos) if precos else None,
        "categorias": categorias,
        "is_verificado": usuario.is_verificado if usuario else False,
    }


_PROVIDER_LOAD_OPTS = (
    selectinload(Prestador.usuario).selectinload(Usuario.enderecos),
    selectinload(Prestador.servicos).selectinload(Servico.categoria),
)


@router.get("/me")
async def get_my_provider_profile(
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if current_user.tipo_usuario not in ("PRESTADOR", "AMBOS"):
        return error_response("FORBIDDEN", "Usuário não é prestador", status_code=403)

    result = await db.execute(
        select(Prestador)
        .where(Prestador.usuario_id == current_user.id)
        .options(*_PROVIDER_LOAD_OPTS)
    )
    prestador = result.scalar_one_or_none()
    if not prestador:
        return error_response("NOT_FOUND", "Perfil de prestador não encontrado", status_code=404)

    return success_response(_prestador_to_dict(prestador))


@router.put("/me")
async def update_my_provider_profile(
    body: UpdateProviderRequest,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if current_user.tipo_usuario not in ("PRESTADOR", "AMBOS"):
        return error_response("FORBIDDEN", "Usuário não é prestador", status_code=403)

    result = await db.execute(
        select(Prestador)
        .where(Prestador.usuario_id == current_user.id)
        .options(*_PROVIDER_LOAD_OPTS)
    )
    prestador = result.scalar_one_or_none()
    if not prestador:
        return error_response("NOT_FOUND", "Perfil de prestador não encontrado", status_code=404)

    if body.descricao is not None:
        prestador.descricao = body.descricao
    if body.is_ativo is not None:
        prestador.is_ativo = body.is_ativo

    await db.commit()
    await db.refresh(prestador)
    return success_response(_prestador_to_dict(prestador))


@router.get("")
async def list_providers(
    categoria_id: Optional[str] = Query(None),
    cidade: Optional[str] = Query(None),
    avaliacao_min: Optional[float] = Query(None),
    order_by: Optional[str] = Query(None),
    limit: int = Query(20, le=100),
    cursor: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
):
    query = (
        select(Prestador)
        .join(Prestador.usuario)
        .where(Prestador.is_ativo == True, Usuario.is_ativo == True)
        .options(*_PROVIDER_LOAD_OPTS)
    )

    if avaliacao_min is not None:
        query = query.where(Prestador.avaliacao >= avaliacao_min)

    if categoria_id:
        query = query.where(Prestador.servicos.any(categoria_id=categoria_id, is_ativo=True))

    if cidade:
        query = query.where(
            Prestador.usuario.has(
                Usuario.enderecos.any(cidade=cidade)
            )
        )

    if cursor:
        query = query.where(Prestador.criado_em < cursor)

    if order_by == "relevancia" and not cursor:
        query = query.order_by(Prestador.avaliacao.desc(), Prestador.criado_em.desc())
    else:
        query = query.order_by(Prestador.criado_em.desc())
    query = query.limit(limit + 1)
    result = await db.execute(query)
    prestadores = result.scalars().all()

    has_more = len(prestadores) > limit
    items = prestadores[:limit]
    next_cursor = items[-1].criado_em.isoformat() if has_more and items else None

    return success_response(
        [_prestador_to_dict(p) for p in items],
        meta={"has_more": has_more, "next_cursor": next_cursor},
    )


@router.get("/{provider_id}")
async def get_provider(provider_id: str, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Prestador)
        .where(Prestador.id == provider_id)
        .options(*_PROVIDER_LOAD_OPTS)
    )
    prestador = result.scalar_one_or_none()
    if not prestador:
        return error_response("NOT_FOUND", "Prestador não encontrado", status_code=404)
    return success_response(_prestador_to_dict(prestador))
