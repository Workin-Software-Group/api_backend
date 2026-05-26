from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import selectinload
from typing import Optional
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.models import Usuario, Prestador, Servico, Categoria, Endereco
from app.schemas.providers import UpdateProviderRequest
from app.core.responses import success_response, error_response

router = APIRouter()


def _prestador_to_dict(p: Prestador) -> dict:
    servicos_ativos = [s for s in p.servicos if s.is_ativo]
    categorias = []
    for servico in servicos_ativos:
        nome = servico.categoria.nome if servico.categoria else None
        if nome and nome not in categorias:
            categorias.append(nome)

    precos = [float(s.preco_base) for s in servicos_ativos if s.preco_base is not None]
    endereco = p.usuario.enderecos[0] if p.usuario and p.usuario.enderecos else None

    return {
        "id": p.id,
        "usuario_id": p.usuario_id,
        "usuario": {
            "id": p.usuario.id,
            "nome": p.usuario.nome,
            "foto_perfil": p.usuario.foto_perfil,
            "is_verificado": p.usuario.is_verificado,
        }
        if p.usuario
        else None,
        "descricao": p.descricao,
        "avaliacao": float(p.avaliacao) if p.avaliacao else 0,
        "total_avaliacoes": p.total_avaliacoes,
        "total_servicos": p.total_servicos,
        "taxa_cancelamento": float(p.taxa_cancelamento) if p.taxa_cancelamento else 0,
        "tempo_resposta_minutos": p.tempo_resposta_minutos,
        "is_ativo": p.is_ativo,
        "categorias": categorias,
        "preco_from": min(precos) if precos else None,
        "cidade": endereco.cidade if endereco else None,
        "latitude": float(endereco.latitude) if endereco and endereco.latitude else None,
        "longitude": float(endereco.longitude) if endereco and endereco.longitude else None,
    }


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
        .options(
            selectinload(Prestador.usuario).selectinload(Usuario.enderecos),
            selectinload(Prestador.servicos).selectinload(Servico.categoria),
        )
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

    result = await db.execute(select(Prestador).where(Prestador.usuario_id == current_user.id))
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
    q: Optional[str] = Query(None),
    categoria_id: Optional[str] = Query(None),
    categoria: Optional[str] = Query(None),
    cidade: Optional[str] = Query(None),
    avaliacao_min: Optional[float] = Query(None),
    min_avaliacao: Optional[float] = Query(None),
    preco_min: Optional[float] = Query(None),
    preco_max: Optional[float] = Query(None),
    verificado: Optional[bool] = Query(None),
    order_by: Optional[str] = Query("relevancia"),
    limit: int = Query(20, le=100),
    cursor: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
):
    query = select(Prestador).where(
        Prestador.is_ativo == True,
        Prestador.servicos.any(Servico.is_ativo == True),
    )

    if q:
        query = query.join(Prestador.usuario).where(
            or_(
                Usuario.nome.ilike(f"%{q}%"),
                Prestador.descricao.ilike(f"%{q}%"),
                Prestador.servicos.any(Servico.titulo.ilike(f"%{q}%")),
                Prestador.servicos.any(Servico.descricao.ilike(f"%{q}%")),
            )
        )

    if categoria_id:
        query = query.where(
            Prestador.servicos.any(
                and_(Servico.categoria_id == categoria_id, Servico.is_ativo == True)
            )
        )

    if categoria:
        names = [c.strip() for c in categoria.split(",") if c.strip()]
        if names:
            query = query.where(
                Prestador.servicos.any(
                    and_(
                        Servico.is_ativo == True,
                        Servico.categoria.has(Categoria.nome.in_(names)),
                    )
                )
            )

    if cidade:
        user_ids = select(Endereco.usuario_id).where(Endereco.cidade.ilike(f"%{cidade}%"))
        query = query.where(Prestador.usuario_id.in_(user_ids))

    rating_min = avaliacao_min if avaliacao_min is not None else min_avaliacao
    if rating_min is not None:
        query = query.where(Prestador.avaliacao >= rating_min)

    if preco_min is not None:
        query = query.where(Prestador.servicos.any(Servico.preco_base >= preco_min))

    if preco_max is not None:
        query = query.where(Prestador.servicos.any(Servico.preco_base <= preco_max))

    if verificado is True:
        query = query.join(Prestador.usuario).where(Usuario.is_verificado == True)

    if cursor:
        query = query.where(Prestador.criado_em < cursor)

    query = query.options(
        selectinload(Prestador.usuario).selectinload(Usuario.enderecos),
        selectinload(Prestador.servicos).selectinload(Servico.categoria),
    )
    if order_by == "avaliacao":
        query = query.order_by(Prestador.avaliacao.desc(), Prestador.total_avaliacoes.desc())
    elif order_by in ("preco", "preco_asc"):
        min_price = (
            select(func.min(Servico.preco_base))
            .where(Servico.prestador_id == Prestador.id, Servico.is_ativo == True)
            .scalar_subquery()
        )
        query = query.order_by(min_price.asc(), Prestador.avaliacao.desc())
    elif order_by == "tempo_resposta":
        query = query.order_by(Prestador.tempo_resposta_minutos.asc())
    else:
        query = query.order_by(Prestador.avaliacao.desc(), Prestador.criado_em.desc())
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
        .options(
            selectinload(Prestador.usuario).selectinload(Usuario.enderecos),
            selectinload(Prestador.servicos).selectinload(Servico.categoria),
        )
    )
    prestador = result.scalar_one_or_none()
    if not prestador:
        return error_response("NOT_FOUND", "Prestador não encontrado", status_code=404)
    return success_response(_prestador_to_dict(prestador))
