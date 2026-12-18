from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, File, Query, UploadFile
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.core.localizacao import condicoes_endereco
from app.core.responses import AppError, error_response, kyc_pendente, success_response
from app.models.models import (
    Categoria,
    Endereco,
    Prestador,
    Solicitacao,
    SolicitacaoFoto,
    Usuario,
    prestador_categorias,
)
from app.schemas.requests import RequestCreate
from app.services import storage
from app.services.notifications import notify
from app.services.schedule import check_request_availability

router = APIRouter()

_LOAD_OPTS = (
    selectinload(Solicitacao.categoria),
    selectinload(Solicitacao.endereco),
    selectinload(Solicitacao.cliente),
    selectinload(Solicitacao.propostas),
    selectinload(Solicitacao.fotos),
)


def _visivel_para(usuario: Usuario):
    """Solicitação aberta a todos, ou direcionada a este prestador."""
    meu_id = usuario.prestador.id if usuario.prestador else None
    return or_(Solicitacao.prestador_id.is_(None), Solicitacao.prestador_id == meu_id)


FOTOS_BUCKET = "solicitacoes"


async def _serializar(
    solicitacoes: list[Solicitacao], current_user: Optional[Usuario] = None
) -> list[dict]:
    """Serializa assinando, numa única chamada, as fotos (bucket privado) de todas."""
    urls = await storage.sign_many(FOTOS_BUCKET, [f.url for s in solicitacoes for f in s.fotos])
    return [_request_to_dict(s, current_user, urls) for s in solicitacoes]


def _request_to_dict(
    s: Solicitacao, current_user: Optional[Usuario] = None, fotos_urls: Optional[dict] = None
) -> dict:
    fotos_urls = fotos_urls or {}
    minha_proposta = None
    if current_user and current_user.tipo_usuario in ("PRESTADOR", "AMBOS"):
        prestador_id = current_user.prestador.id if current_user.prestador else None
        if prestador_id:
            minha_proposta = next(
                (
                    p
                    for p in s.propostas
                    if p.prestador_id == prestador_id
                    and p.status in ("ENVIADA", "CONTRAPROPOSTA")
                ),
                None,
            )

    return {
        "id": s.id,
        "titulo": s.titulo,
        "descricao": s.descricao,
        "urgencia": s.urgencia,
        "status": s.status,
        "categoria_id": s.categoria_id,
        "endereco_id": s.endereco_id,
        "prestador_id": s.prestador_id,
        "cliente_id": s.cliente_id,
        "fotos": [fotos_urls[f.url] for f in s.fotos if f.url in fotos_urls],
        "criado_em": s.criado_em.isoformat() if s.criado_em else None,
        "data_atendimento": s.data_atendimento.isoformat() if s.data_atendimento else None,
        "hora_atendimento": s.hora_atendimento.strftime("%H:%M") if s.hora_atendimento else None,
        "cliente": {
            "id": s.cliente.id,
            "nome": s.cliente.nome,
            "foto_perfil": s.cliente.foto_perfil,
        }
        if s.cliente
        else None,
        "categoria": {
            "id": s.categoria.id,
            "nome": s.categoria.nome,
        }
        if s.categoria
        else None,
        "endereco": {
            "id": s.endereco.id,
            "rua": s.endereco.rua,
            "numero": s.endereco.numero,
            "bairro": s.endereco.bairro,
            "cidade": s.endereco.cidade,
            "estado": s.endereco.estado,
        }
        if s.endereco
        else None,
        "total_propostas": len(s.propostas),
        "minha_proposta": {
            "id": minha_proposta.id,
            "status": minha_proposta.status,
            "valor": float(minha_proposta.valor) if minha_proposta.valor else None,
        }
        if minha_proposta
        else None,
    }


@router.post("/upload")
async def upload_request_photo(
    file: UploadFile = File(...),
    current_user: Usuario = Depends(get_current_user),
):
    if current_user.tipo_usuario not in ("CLIENTE", "AMBOS"):
        return error_response("FORBIDDEN", "Apenas clientes podem anexar fotos", status_code=403)

    path = await storage.upload_file(FOTOS_BUCKET, current_user.id, file)
    return success_response({"path": path})


@router.post("", status_code=201)
async def create_request(
    body: RequestCreate,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if current_user.tipo_usuario not in ("CLIENTE", "AMBOS"):
        return error_response("FORBIDDEN", "Apenas clientes podem criar solicitações", status_code=403)
    if bloqueio := kyc_pendente(current_user, "publicar solicitações"):
        return bloqueio

    count_result = await db.execute(
        select(func.count()).select_from(Solicitacao).where(
            Solicitacao.cliente_id == current_user.id,
            Solicitacao.status.in_(["ABERTA", "EM_NEGOCIACAO"]),
        )
    )
    count = count_result.scalar()
    if count >= settings.MAX_OPEN_REQUESTS:
        return error_response(
            "REQUEST_LIMIT_REACHED",
            f"Limite de {settings.MAX_OPEN_REQUESTS} solicitações abertas atingido",
            status_code=400,
        )

    addr_result = await db.execute(
        select(Endereco).where(Endereco.id == body.endereco_id, Endereco.usuario_id == current_user.id)
    )
    if not addr_result.scalar_one_or_none():
        return error_response("NOT_FOUND", "Endereço não encontrado", field="endereco_id", status_code=404)

    cat_result = await db.execute(select(Categoria).where(Categoria.id == body.categoria_id, Categoria.is_ativo == True))
    if not cat_result.scalar_one_or_none():
        return error_response("NOT_FOUND", "Categoria não encontrada", field="categoria_id", status_code=404)

    if len(body.fotos) > settings.MAX_REQUEST_PHOTOS:
        return error_response(
            "TOO_MANY_PHOTOS",
            f"Limite de {settings.MAX_REQUEST_PHOTOS} fotos por solicitação",
            field="fotos",
            status_code=400,
        )

    fotos_paths = [storage.to_path(f) for f in body.fotos]
    if not all(storage.is_owned_path(p, current_user.id) for p in fotos_paths):
        return error_response(
            "INVALID_MEDIA_URL", "Foto inválida: envie o arquivo pelo upload", field="fotos", status_code=400
        )

    alvo = None
    if body.prestador_id:
        alvo = await db.scalar(
            select(Prestador).where(Prestador.id == body.prestador_id, Prestador.is_ativo == True)
        )
        if not alvo or alvo.usuario_id == current_user.id:
            return error_response("NOT_FOUND", "Prestador não encontrado", field="prestador_id", status_code=404)

    await check_request_availability(
        db, body.data_atendimento, body.hora_atendimento, cliente_id=current_user.id,
    )
    solicitacao = Solicitacao(
        cliente_id=current_user.id,
        categoria_id=body.categoria_id,
        titulo=body.titulo,
        descricao=body.descricao,
        endereco_id=body.endereco_id,
        prestador_id=alvo.id if alvo else None,
        fotos=[SolicitacaoFoto(url=p) for p in fotos_paths],
        urgencia=body.urgencia.value,
        status="ABERTA",
        data_atendimento=body.data_atendimento,
        hora_atendimento=body.hora_atendimento,
    )
    db.add(solicitacao)
    await db.flush()  # gera solicitacao.id para as notificações

    if alvo:
        notify(
            db, alvo.usuario_id, "NOVA_SOLICITACAO", "Nova solicitação para você",
            solicitacao.titulo, "solicitacao_prestador", solicitacao.id,
        )
    else:
        # ponytail: uma linha por prestador da categoria; filtrar por região/limitar se a base crescer
        prestadores = await db.scalars(
            select(Prestador.usuario_id)
            .join(prestador_categorias, prestador_categorias.c.prestador_id == Prestador.id)
            .where(
                prestador_categorias.c.categoria_id == body.categoria_id,
                Prestador.is_ativo == True,
                Prestador.usuario_id != current_user.id,
            )
        )
        for usuario_id in prestadores.all():
            notify(
                db, usuario_id, "NOVA_SOLICITACAO", "Nova solicitação na sua categoria",
                solicitacao.titulo, "solicitacao_prestador", solicitacao.id,
            )

    await db.commit()
    result = await db.execute(
        select(Solicitacao)
        .where(Solicitacao.id == solicitacao.id)
        .options(*_LOAD_OPTS)
    )
    solicitacao = result.scalar_one()
    return success_response((await _serializar([solicitacao], current_user))[0], status_code=201)


@router.get("")
async def list_requests(
    status: Optional[str] = Query(None),
    limit: int = Query(20, le=100),
    cursor: Optional[str] = Query(None),
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if current_user.tipo_usuario in ("CLIENTE",):
        query = select(Solicitacao).where(Solicitacao.cliente_id == current_user.id)
    elif current_user.tipo_usuario == "PRESTADOR":
        query = select(Solicitacao).where(
            Solicitacao.status.in_(["ABERTA", "EM_NEGOCIACAO"]), _visivel_para(current_user)
        )
    else:
        query = select(Solicitacao).where(Solicitacao.cliente_id == current_user.id)

    if status:
        statuses = [item.strip() for item in status.split(",") if item.strip()]
        if len(statuses) == 1:
            query = query.where(Solicitacao.status == statuses[0])
        elif statuses:
            query = query.where(Solicitacao.status.in_(statuses))
    if cursor:
        query = query.where(Solicitacao.criado_em < cursor)

    query = query.options(*_LOAD_OPTS).order_by(Solicitacao.criado_em.desc()).limit(limit + 1)
    result = await db.execute(query)
    items = result.scalars().all()

    has_more = len(items) > limit
    page = items[:limit]
    next_cursor = page[-1].criado_em.isoformat() if has_more and page else None

    return success_response(
        await _serializar(page, current_user),
        meta={"has_more": has_more, "next_cursor": next_cursor},
    )


@router.get("/available")
async def list_available_requests(
    categoria_id: Optional[str] = Query(None),
    urgencia: Optional[str] = Query(None),
    estado: Optional[str] = Query(None),
    cidade: Optional[str] = Query(None),
    limit: int = Query(20, le=100),
    cursor: Optional[str] = Query(None),
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if current_user.tipo_usuario not in ("PRESTADOR", "AMBOS"):
        return error_response("FORBIDDEN", "Apenas prestadores podem ver solicitações disponíveis", status_code=403)

    query = select(Solicitacao).where(Solicitacao.status == "ABERTA", _visivel_para(current_user))
    if categoria_id:
        query = query.where(Solicitacao.categoria_id == categoria_id)
    else:
        prestador_result = await db.execute(
            select(Prestador)
            .where(Prestador.usuario_id == current_user.id)
            .options(selectinload(Prestador.categorias))
        )
        prestador = prestador_result.scalar_one_or_none()
        if prestador and prestador.categorias:
            categoria_ids = [c.id for c in prestador.categorias]
            query = query.where(Solicitacao.categoria_id.in_(categoria_ids))
    if urgencia:
        query = query.where(Solicitacao.urgencia == urgencia)
    local = condicoes_endereco(estado, cidade, principal=False)
    if isinstance(local, str):
        return success_response([], meta={"has_more": False, "next_cursor": None})
    if local:
        query = query.join(Solicitacao.endereco).where(*local)
    if cursor:
        query = query.where(Solicitacao.criado_em < cursor)

    query = query.options(*_LOAD_OPTS).order_by(Solicitacao.criado_em.desc()).limit(limit + 1)
    result = await db.execute(query)
    items = result.scalars().all()

    has_more = len(items) > limit
    page = items[:limit]
    next_cursor = page[-1].criado_em.isoformat() if has_more and page else None

    return success_response(
        await _serializar(page, current_user),
        meta={"has_more": has_more, "next_cursor": next_cursor},
    )


@router.get("/{request_id}/schedule-check")
async def check_request_schedule(
    request_id: UUID,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    prestador = current_user.prestador
    if current_user.tipo_usuario not in ("PRESTADOR", "AMBOS") or not prestador:
        return error_response("FORBIDDEN", "Apenas prestadores podem verificar a agenda da proposta", status_code=403)
    sol = await db.scalar(
        select(Solicitacao).where(
            Solicitacao.id == str(request_id),
            Solicitacao.cliente_id != current_user.id,
            Solicitacao.status.in_(("ABERTA", "EM_NEGOCIACAO")),
            _visivel_para(current_user),
        )
    )
    if not sol:
        return error_response("NOT_FOUND", "Solicitação não disponível para proposta", status_code=404)
    try:
        await check_request_availability(
            db, sol.data_atendimento, sol.hora_atendimento,
            cliente_id=sol.cliente_id, prestador_id=prestador.id,
        )
    except AppError as exc:
        if exc.error_code not in ("SCHEDULE_CONFLICT", "INVALID_REQUEST_DATE", "INVALID_REQUEST_TIME"):
            raise
        return success_response({"disponivel": False, "mensagem": exc.error_message})
    return success_response({"disponivel": True})


@router.get("/{request_id}")
async def get_request(
    request_id: str,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Solicitacao).where(Solicitacao.id == request_id).options(*_LOAD_OPTS)
    )
    sol = result.scalar_one_or_none()
    if not sol:
        return error_response("NOT_FOUND", "Solicitação não encontrada", status_code=404)

    if sol.cliente_id != current_user.id:
        if current_user.tipo_usuario not in ("PRESTADOR", "AMBOS"):
            return error_response("FORBIDDEN", "Acesso negado", status_code=403)

        pres_result = await db.execute(select(Prestador).where(Prestador.usuario_id == current_user.id))
        prestador = pres_result.scalar_one_or_none()
        has_proposal = bool(prestador) and any(p.prestador_id == prestador.id for p in sol.propostas)

        if sol.prestador_id and (not prestador or sol.prestador_id != prestador.id):
            return error_response("FORBIDDEN", "Acesso negado", status_code=403)
        if sol.status not in ("ABERTA", "EM_NEGOCIACAO") and not has_proposal:
            return error_response("FORBIDDEN", "Acesso negado", status_code=403)

    return success_response((await _serializar([sol], current_user))[0])


@router.patch("/{request_id}/cancel")
async def cancel_request(
    request_id: str,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Solicitacao).where(Solicitacao.id == request_id).options(*_LOAD_OPTS)
    )
    sol = result.scalar_one_or_none()
    if not sol:
        return error_response("NOT_FOUND", "Solicitação não encontrada", status_code=404)

    if sol.cliente_id != current_user.id:
        return error_response("FORBIDDEN", "Acesso negado", status_code=403)

    if sol.status not in ("ABERTA", "EM_NEGOCIACAO"):
        return error_response("INVALID_STATUS", "Solicitação não pode ser cancelada", status_code=400)

    sol.status = "CANCELADA"
    prestador_ids = {p.prestador_id for p in sol.propostas if p.status in ("ENVIADA", "CONTRAPROPOSTA")}
    if prestador_ids:
        usuarios = await db.scalars(select(Prestador.usuario_id).where(Prestador.id.in_(prestador_ids)))
        for usuario_id in usuarios.all():
            notify(
                db, usuario_id, "SOLICITACAO_CANCELADA", "Solicitação cancelada",
                f"O cliente cancelou \"{sol.titulo}\".", "solicitacao_prestador", sol.id,
            )
    await db.commit()
    return success_response((await _serializar([sol], current_user))[0])
