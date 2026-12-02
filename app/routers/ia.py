import hmac

from fastapi import APIRouter, Depends, Header
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.database import get_db
from app.core.localizacao import consulta_usuarios_no_local, escolher_endereco_principal
from app.core.responses import error_response
from app.models.models import Categoria, Conversation, Prestador, Servico, Usuario
from app.schemas.ia import ConversationMessageRequest, SearchContextRequest

router = APIRouter()


def _check_searchia_key(x_searchia_key: str | None):
    expected = settings.SEARCHIA_API_KEY
    if not expected:
        return error_response(
            "MISCONFIGURED", "SEARCHIA_API_KEY não configurada", status_code=503
        )
    if not x_searchia_key or not hmac.compare_digest(x_searchia_key, expected):
        return error_response("FORBIDDEN", "Chave do searchIA invalida", status_code=403)
    return None


def _local_do_prestador(provider: Prestador) -> tuple[str | None, str | None]:
    usuario = provider.usuario
    endereco = escolher_endereco_principal(usuario.enderecos if usuario else [])
    if endereco is None:
        return None, None
    return endereco.cidade, endereco.estado


def _provider_line(provider: Prestador) -> str:
    services = [service for service in provider.servicos if service.is_ativo]
    categories = sorted(
        {
            service.categoria.nome
            for service in services
            if service.categoria and service.categoria.nome
        }
    )
    prices = [float(service.preco_base) for service in services if service.preco_base is not None]
    service_titles = [service.titulo for service in services[:3] if service.titulo]
    price_text = f"R$ {min(prices):.2f}" if prices else "nao informado"
    cidade, estado = _local_do_prestador(provider)
    local = ", ".join(parte for parte in (cidade, estado) if parte) or "nao informado"

    return (
        f"- {provider.usuario.nome if provider.usuario else 'Prestador'} | "
        f"local: {local} | "
        f"categorias: {', '.join(categories) or 'nao informado'} | "
        f"servicos: {', '.join(service_titles) or 'nao informado'} | "
        f"avaliacao: {float(provider.avaliacao or 0):.1f} "
        f"({provider.total_avaliacoes or 0} avaliacoes) | "
        f"preco a partir de: {price_text}"
    )


def _provider_payload(provider: Prestador) -> dict:
    services = [service for service in provider.servicos if service.is_ativo]
    categories = sorted(
        {
            service.categoria.nome
            for service in services
            if service.categoria and service.categoria.nome
        }
    )
    prices = [float(service.preco_base) for service in services if service.preco_base is not None]
    cidade, estado = _local_do_prestador(provider)

    return {
        "id": provider.id,
        "usuario_id": provider.usuario_id,
        "usuario": {
            "id": provider.usuario.id if provider.usuario else provider.usuario_id,
            "nome": provider.usuario.nome if provider.usuario else "Prestador",
            "foto_perfil": provider.usuario.foto_perfil if provider.usuario else None,
            "is_verificado": provider.usuario.is_verificado if provider.usuario else False,
            "is_premium": bool(provider.usuario.is_premium) if provider.usuario else False,
        },
        "descricao": provider.descricao,
        "avaliacao": float(provider.avaliacao or 0),
        "total_avaliacoes": provider.total_avaliacoes or 0,
        "total_servicos": provider.total_servicos or 0,
        "taxa_cancelamento": float(provider.taxa_cancelamento or 0),
        "tempo_resposta_minutos": provider.tempo_resposta_minutos or 0,
        "is_ativo": provider.is_ativo,
        "categorias": categories,
        "preco_from": min(prices) if prices else None,
        "cidade": cidade,
        "estado": estado,
        "is_verificado": provider.usuario.is_verificado if provider.usuario else False,
        "is_premium": bool(provider.usuario.is_premium) if provider.usuario else False,
    }


@router.post("/search-context")
async def search_context(
    body: SearchContextRequest,
    x_searchia_key: str | None = Header(default=None, alias="X-SearchIA-Key"),
    db: AsyncSession = Depends(get_db),
):
    auth_error = _check_searchia_key(x_searchia_key)
    if auth_error:
        return auth_error

    terms = [term for term in body.message.strip().split() if len(term) > 2]
    filters = []
    for term in terms[:8]:
        like = f"%{term}%"
        filters.append(Usuario.nome.ilike(like))
        filters.append(Prestador.descricao.ilike(like))
        filters.append(Servico.titulo.ilike(like))
        filters.append(Servico.descricao.ilike(like))
        filters.append(Categoria.nome.ilike(like))

    query = (
        select(Prestador)
        .join(Prestador.usuario)
        .join(Prestador.servicos)
        .outerjoin(Servico.categoria)
        .where(Prestador.is_ativo == True, Servico.is_ativo == True)
        .options(
            selectinload(Prestador.usuario).selectinload(Usuario.enderecos),
            selectinload(Prestador.servicos).selectinload(Servico.categoria),
        )
        .order_by(Prestador.avaliacao.desc(), Prestador.total_avaliacoes.desc())
        .limit(8)
    )
    if filters:
        query = query.where(or_(*filters))

    filtro_local = consulta_usuarios_no_local(body.estado, body.cidade)
    if isinstance(filtro_local, str):
        return {
            "context": "Nenhum prestador real encontrado para essa busca.",
            "providers": [],
        }
    if filtro_local is not None:
        query = query.where(Prestador.usuario_id.in_(filtro_local))

    result = await db.execute(query)
    providers = result.unique().scalars().all()

    if not providers:
        return {
            "context": "Nenhum prestador real encontrado para essa busca.",
            "providers": [],
        }

    context = "Prestadores reais encontrados no Workin:\n" + "\n".join(
        _provider_line(provider) for provider in providers
    )
    return {
        "context": context,
        "providers": [_provider_payload(provider) for provider in providers],
    }


@router.get("/conversations/{session_id}")
async def conversation_history(
    session_id: str,
    x_searchia_key: str | None = Header(default=None, alias="X-SearchIA-Key"),
    db: AsyncSession = Depends(get_db),
):
    auth_error = _check_searchia_key(x_searchia_key)
    if auth_error:
        return auth_error

    result = await db.execute(
        select(Conversation)
        .where(Conversation.session_id == session_id)
        .order_by(Conversation.criado_em.asc())
        .limit(30)
    )
    return [
        {
            "role": item.role,
            "content": item.content,
            "created_at": item.criado_em,
        }
        for item in result.scalars().all()
    ]


@router.post("/conversations/{session_id}/messages")
async def add_conversation_message(
    session_id: str,
    body: ConversationMessageRequest,
    x_searchia_key: str | None = Header(default=None, alias="X-SearchIA-Key"),
    db: AsyncSession = Depends(get_db),
):
    auth_error = _check_searchia_key(x_searchia_key)
    if auth_error:
        return auth_error

    message = Conversation(session_id=session_id, role=body.role, content=body.content)
    db.add(message)
    await db.commit()
    return {"ok": True}
