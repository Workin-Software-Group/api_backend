import hmac

from fastapi import APIRouter, Depends, Header
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.database import get_db
from app.core.localizacao import consulta_usuarios_no_local, escolher_endereco_principal, fold
from app.core.responses import error_response
from app.models.models import Certificado, Conversation, Prestador, Servico, Usuario
from app.schemas.ia import ConversationMessageRequest, SearchContextRequest

_LIMITE_CANDIDATOS = 30
_LIMITE_RESPOSTA = 8
_BIO_MAX = 400
_SEM_COMPATIVEL = "Nenhum prestador verificado compativel com essa busca."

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


def _termos_da_busca(message: str) -> list[str]:
    termos = []
    for parte in message.strip().split():
        bruto = "".join(caractere for caractere in parte if caractere.isalnum())
        if len(bruto) <= 2:
            continue
        termo = fold(bruto)
        if termo and termo not in termos:
            termos.append(termo)
        if len(termos) == 8:
            break
    return termos


def _contem(texto: str | None, termo: str) -> bool:
    return termo in fold(texto)


def _servicos_ativos(provider: Prestador) -> list:
    return [service for service in provider.servicos if service.is_ativo]


def _pontuar_prestador(provider: Prestador, termos: list[str]) -> int:
    if not termos:
        return 0
    servicos = _servicos_ativos(provider)
    nome = provider.usuario.nome if provider.usuario else ""
    pontos = 0
    for termo in termos:
        if _contem(provider.descricao, termo):
            pontos += 3
        if any(_contem(service.descricao, termo) for service in servicos):
            pontos += 3
        if any(_contem(service.titulo, termo) for service in servicos):
            pontos += 1
        if any(
            service.categoria and _contem(service.categoria.nome, termo) for service in servicos
        ):
            pontos += 1
        if _contem(nome, termo):
            pontos += 1
    return pontos


def _ordenar_prestadores(providers: list[Prestador], termos: list[str]) -> list[Prestador]:
    if not termos:
        return list(providers)[:_LIMITE_RESPOSTA]
    pontuados = [
        (provider, _pontuar_prestador(provider, termos))
        for provider in providers
    ]
    compativeis = [item for item in pontuados if item[1] > 0]
    compativeis.sort(
        key=lambda item: (
            item[1],
            float(item[0].avaliacao or 0),
            item[0].total_avaliacoes or 0,
        ),
        reverse=True,
    )
    return [provider for provider, _pontos in compativeis[:_LIMITE_RESPOSTA]]


def _bio_resumida(provider: Prestador) -> str:
    texto = " ".join((provider.descricao or "").split())
    if not texto:
        return "nao informada"
    if len(texto) <= _BIO_MAX:
        return texto
    return texto[:_BIO_MAX].rstrip() + "..."


def _cidades_de_atuacao(provider: Prestador) -> str:
    enderecos = list(provider.usuario.enderecos) if provider.usuario else []
    principal = escolher_endereco_principal(enderecos)
    if principal is None:
        return "nao informada"
    local = ", ".join(parte for parte in (principal.cidade, principal.estado) if parte)
    return local or "nao informada"


def _nomes_certificados(provider: Prestador) -> list[str]:
    return sorted(
        {
            certificado.categoria.nome
            for certificado in provider.certificados
            if certificado.status == "APROVADO"
            and certificado.categoria
            and certificado.categoria.nome
        }
    )


def _certificados_aprovados(provider: Prestador) -> str:
    nomes = _nomes_certificados(provider)
    if not nomes:
        return "sem certificado aprovado"
    return ", ".join(nomes)


def _areas_payload(provider: Prestador) -> list[dict]:
    enderecos = list(provider.usuario.enderecos) if provider.usuario else []
    principal = escolher_endereco_principal(enderecos)
    if principal is None or (not principal.cidade and not principal.estado):
        return []
    return [
        {
            "cidade": principal.cidade,
            "estado": principal.estado,
            "is_principal": True,
        }
    ]


def _provider_line(provider: Prestador) -> str:
    services = _servicos_ativos(provider)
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

    return (
        f"- {provider.usuario.nome if provider.usuario else 'Prestador'} | "
        f"cidades: {_cidades_de_atuacao(provider)} | "
        f"bio: {_bio_resumida(provider)} | "
        f"categorias: {', '.join(categories) or 'nao informado'} | "
        f"servicos: {', '.join(service_titles) or 'nao informado'} | "
        f"certificados: {_certificados_aprovados(provider)} | "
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
        "certificados": [{"categoria": nome} for nome in _nomes_certificados(provider)],
        "areas": _areas_payload(provider),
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

    filtro_local = consulta_usuarios_no_local(body.estado, body.cidade)
    if isinstance(filtro_local, str):
        return {"context": _SEM_COMPATIVEL, "providers": []}

    query = (
        select(Prestador)
        .join(Prestador.usuario)
        .join(Prestador.servicos)
        .where(
            Prestador.is_ativo == True,
            Servico.is_ativo == True,
            Usuario.is_ativo == True,
            Usuario.is_verificado == True,
        )
        .options(
            selectinload(Prestador.usuario).selectinload(Usuario.enderecos),
            selectinload(Prestador.servicos).selectinload(Servico.categoria),
            selectinload(Prestador.certificados).selectinload(Certificado.categoria),
        )
        .order_by(Prestador.avaliacao.desc(), Prestador.total_avaliacoes.desc())
        .limit(_LIMITE_CANDIDATOS)
    )
    if filtro_local is not None:
        query = query.where(Prestador.usuario_id.in_(filtro_local))

    result = await db.execute(query)
    providers = _ordenar_prestadores(
        list(result.unique().scalars().all()),
        _termos_da_busca(body.message),
    )

    if not providers:
        return {"context": _SEM_COMPATIVEL, "providers": []}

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
