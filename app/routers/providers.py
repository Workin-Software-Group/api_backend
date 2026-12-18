from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.core.localizacao import escolher_endereco_principal, consulta_usuarios_no_local
from app.core.responses import error_response, success_response
from app.models.models import Categoria, Certificado, OrdemServico, Prestador, Proposta, Servico, Usuario
from app.schemas.providers import UpdateProviderRequest
from app.services import photo_review, storage

router = APIRouter()


class CapaInvalida(Exception):
    """Capa que não veio do upload deste prestador."""


def normalizar_foto_capa(valor: Optional[str], usuario_id: str) -> Optional[str]:
    """Guarda o caminho no bucket. Vazio remove. Arquivo do aparelho não entra."""
    texto = (valor or "").strip()
    if not texto:
        return None
    if storage.is_legacy_mock_url(texto):
        raise CapaInvalida()
    caminho = storage.to_path(texto)
    if (
        len(caminho) > 500
        or any(caractere.isspace() for caractere in caminho)
        or not storage.is_owned_path(caminho, usuario_id)
    ):
        raise CapaInvalida()
    return caminho


def url_foto_capa(valor: Optional[str]) -> Optional[str]:
    if not valor or storage.is_legacy_mock_url(valor):
        return None
    return storage.get_public_url(valor)


def _areas_atendimento(enderecos) -> list[dict]:
    itens = list(enderecos or [])
    itens.sort(
        key=lambda endereco: (
            not bool(endereco.is_principal),
            endereco.criado_em is None,
            endereco.criado_em or "",
            endereco.id or "",
        )
    )
    areas = []
    for endereco in itens:
        if not any(
            (getattr(endereco, campo, None) or "").strip()
            for campo in ("bairro", "cidade", "estado")
        ):
            continue
        areas.append(
            {
                "apelido": endereco.apelido,
                "bairro": endereco.bairro,
                "cidade": endereco.cidade,
                "estado": endereco.estado,
                "is_principal": bool(endereco.is_principal),
                "raio_atuacao_km": endereco.raio_atuacao_km,
            }
        )
    return areas


def _certificados_aprovados(p: Prestador) -> list:
    aprovados = []
    for certificado in p.certificados or []:
        if certificado.status != "APROVADO":
            continue
        nome = certificado.categoria.nome if certificado.categoria and certificado.categoria.nome else None
        if not nome:
            continue
        aprovados.append({"categoria_id": certificado.categoria_id, "categoria": nome})
    return aprovados


def _prestador_to_dict(p: Prestador) -> dict:
    usuario = p.usuario
    enderecos = usuario.enderecos if usuario else []
    endereco = escolher_endereco_principal(enderecos)
    areas = _areas_atendimento(enderecos)
    servicos_ativos = [servico for servico in p.servicos if servico.is_ativo]
    certificados_aprovados = _certificados_aprovados(p)
    categorias_certificadas = {item["categoria_id"] for item in certificados_aprovados}
    categorias = sorted(
        {
            servico.categoria.nome
            for servico in servicos_ativos
            if servico.categoria and servico.categoria.nome
        }
    )
    precos = [
        float(servico.preco_base)
        for servico in servicos_ativos
        if servico.preco_base is not None
    ]

    return {
        "id": p.id,
        "usuario_id": p.usuario_id,
        "nome": usuario.nome if usuario else "Prestador",
        "foto_perfil": usuario.foto_perfil if usuario else None,
        "usuario": {
            "id": usuario.id,
            "nome": usuario.nome,
            "foto_perfil": usuario.foto_perfil,
            "is_verificado": usuario.is_verificado,
            "is_premium": bool(usuario.is_premium),
        }
        if usuario
        else {
            "id": p.usuario_id,
            "nome": "Prestador",
            "foto_perfil": None,
            "is_verificado": False,
            "is_premium": False,
        },
        "descricao": p.descricao,
        "foto_capa": url_foto_capa(p.foto_capa),
        "avaliacao": float(p.avaliacao) if p.avaliacao else 0,
        "total_avaliacoes": p.total_avaliacoes,
        "total_servicos": p.total_servicos,
        "taxa_cancelamento": float(p.taxa_cancelamento) if p.taxa_cancelamento else 0,
        "tempo_resposta_minutos": p.tempo_resposta_minutos,
        "is_ativo": p.is_ativo,
        "is_verificado": usuario.is_verificado if usuario else False,
        "is_premium": bool(usuario.is_premium) if usuario else False,
        "categorias": categorias,
        "minhas_categorias": [{"id": c.id, "nome": c.nome} for c in p.categorias],
        "categoria_ids": [c.id for c in p.categorias],
        "certificados": certificados_aprovados,
        "tipo_servico": categorias[0] if categorias else None,
        "preco_from": min(precos) if precos else None,
        "bairro": endereco.bairro if endereco else None,
        "cidade": endereco.cidade if endereco else None,
        "estado": endereco.estado if endereco else None,
        "areas": areas,
        "latitude": float(endereco.latitude)
        if endereco and endereco.latitude is not None
        else None,
        "longitude": float(endereco.longitude)
        if endereco and endereco.longitude is not None
        else None,
        "servicos": [
            {
                "id": servico.id,
                "titulo": servico.titulo,
                "descricao": servico.descricao,
                "categoria": servico.categoria.nome if servico.categoria else None,
                "preco_base": float(servico.preco_base)
                if servico.preco_base is not None
                else None,
                "certificado": servico.categoria_id in categorias_certificadas,
            }
            for servico in servicos_ativos
        ],
    }


def _provider_options():
    return (
        selectinload(Prestador.usuario).selectinload(Usuario.enderecos),
        selectinload(Prestador.servicos).selectinload(Servico.categoria),
        selectinload(Prestador.categorias),
        selectinload(Prestador.certificados).selectinload(Certificado.categoria),
    )


async def _desempenho_prestador(db: AsyncSession, prestador_id: str) -> dict:
    servicos_concluidos = (
        select(func.count())
        .select_from(OrdemServico)
        .where(
            OrdemServico.prestador_id == prestador_id,
            OrdemServico.status.in_(("CONCLUIDO", "FINALIZADO")),
        )
        .scalar_subquery()
    )
    result = await db.execute(
        select(
            servicos_concluidos,
            func.count().filter(Proposta.status == "ACEITA"),
            func.count(),
        )
        .select_from(Proposta)
        .where(
            Proposta.prestador_id == prestador_id,
            Proposta.status.in_(("ACEITA", "RECUSADA")),
        )
    )
    concluidos, aceitas, decididas = result.one()
    return {
        "servicos_concluidos": concluidos,
        "taxa_aceite": round(100 * aceitas / decididas, 1) if decididas else None,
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
        .options(*_provider_options())
    )
    prestador = result.scalar_one_or_none()
    if not prestador:
        return error_response("NOT_FOUND", "Perfil de prestador não encontrado", status_code=404)

    return success_response({
        **_prestador_to_dict(prestador),
        "desempenho": await _desempenho_prestador(db, prestador.id),
    })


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
        .options(*_provider_options())
    )
    prestador = result.scalar_one_or_none()
    if not prestador:
        return error_response("NOT_FOUND", "Perfil de prestador não encontrado", status_code=404)

    capa_anterior = None
    capa_nova = None
    trocou_capa = False
    if body.foto_capa is not None:
        try:
            capa_nova = normalizar_foto_capa(body.foto_capa, current_user.id)
        except CapaInvalida:
            return error_response(
                "INVALID_MEDIA_URL",
                "Capa inválida: envie a imagem pelo upload",
                field="foto_capa",
                status_code=400,
            )
        capa_anterior = prestador.foto_capa
        anterior = storage.to_path(capa_anterior) if capa_anterior else None
        trocou_capa = capa_nova != anterior

    if body.descricao is not None:
        prestador.descricao = body.descricao
    if body.is_ativo is not None:
        prestador.is_ativo = body.is_ativo
    if body.categoria_ids is not None:
        result = await db.execute(select(Categoria).where(Categoria.id.in_(body.categoria_ids)))
        prestador.categorias = result.scalars().all()
    if trocou_capa:
        prestador.foto_capa = capa_nova
        # Publica na hora; a troca entra na fila de revisão do Gestor.
        await photo_review.registrar_troca(
            db, current_user.id, photo_review.TIPO_CAPA, capa_nova, prestador_id=prestador.id
        )

    await db.commit()
    if trocou_capa and capa_anterior and capa_anterior != capa_nova:
        await storage.delete_file("portfolio", capa_anterior)
    result = await db.execute(
        select(Prestador)
        .where(Prestador.id == prestador.id)
        .options(*_provider_options())
    )
    prestador = result.scalar_one()
    return success_response(_prestador_to_dict(prestador))


@router.get("")
async def list_providers(
    q: Optional[str] = Query(None),
    categoria_id: Optional[str] = Query(None),
    categoria: Optional[str] = Query(None, max_length=600),
    cidade: Optional[str] = Query(None),
    estado: Optional[str] = Query(None),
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
    query = (
        select(Prestador)
        .join(Prestador.usuario)
        .where(
            Prestador.is_ativo == True,
            Usuario.is_ativo == True,

        )
    )

    if q:
        query = query.where(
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
        nomes = list(
            dict.fromkeys(
                nome.strip().lower() for nome in categoria.split(",") if nome.strip()
            )
        )[:10]
        if nomes:
            query = query.where(
                Prestador.servicos.any(
                    and_(
                        Servico.is_ativo == True,
                        Servico.categoria.has(func.lower(Categoria.nome).in_(nomes)),
                    )
                )
            )

    filtro_local = consulta_usuarios_no_local(estado, cidade)
    if isinstance(filtro_local, str):
        return success_response([], meta={"has_more": False, "next_cursor": None})
    if filtro_local is not None:
        query = query.where(Prestador.usuario_id.in_(filtro_local))

    rating_min = avaliacao_min if avaliacao_min is not None else min_avaliacao
    if rating_min is not None:
        query = query.where(Prestador.avaliacao >= rating_min)

    if preco_min is not None:
        query = query.where(
            Prestador.servicos.any(
                and_(Servico.is_ativo == True, Servico.preco_base >= preco_min)
            )
        )

    if preco_max is not None:
        query = query.where(
            Prestador.servicos.any(
                and_(Servico.is_ativo == True, Servico.preco_base <= preco_max)
            )
        )

    if verificado is True:
        query = query.where(Usuario.is_verificado == True)

    if cursor:
        query = query.where(Prestador.criado_em < cursor)

    query = query.options(*_provider_options())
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
        .options(*_provider_options())
    )
    prestador = result.scalar_one_or_none()
    if not prestador:
        return error_response("NOT_FOUND", "Prestador não encontrado", status_code=404)
    return success_response(_prestador_to_dict(prestador))
