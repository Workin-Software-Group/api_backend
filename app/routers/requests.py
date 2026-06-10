from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from sqlalchemy.orm import selectinload
from typing import Optional
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.core.config import settings
from app.models.models import Usuario, Prestador, Solicitacao, Proposta, Endereco, Categoria
from app.schemas.requests import RequestCreate
from app.core.responses import success_response, error_response

router = APIRouter()

_LOAD_OPTS = [
    selectinload(Solicitacao.cliente),
    selectinload(Solicitacao.categoria),
    selectinload(Solicitacao.endereco),
]


def _request_to_dict(s: Solicitacao) -> dict:
    return {
        "id": s.id,
        "titulo": s.titulo,
        "descricao": s.descricao,
        "urgencia": s.urgencia,
        "status": s.status,
        "categoria_id": s.categoria_id,
        "endereco_id": s.endereco_id,
        "cliente_id": s.cliente_id,
        "criado_em": s.criado_em.isoformat() if s.criado_em else None,
        "cliente": {
            "id": s.cliente.id,
            "nome": s.cliente.nome,
            "foto_perfil": s.cliente.foto_perfil,
        } if s.cliente else None,
        "categoria": {
            "id": s.categoria.id,
            "nome": s.categoria.nome,
        } if s.categoria else None,
        "endereco": {
            "id": s.endereco.id,
            "rua": s.endereco.rua,
            "numero": s.endereco.numero,
            "bairro": s.endereco.bairro,
            "cidade": s.endereco.cidade,
            "estado": s.endereco.estado,
        } if s.endereco else None,
    }


@router.post("", status_code=201)
async def create_request(
    body: RequestCreate,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if current_user.tipo_usuario not in ("CLIENTE", "AMBOS"):
        return error_response("FORBIDDEN", "Apenas clientes podem criar solicitações", status_code=403)

    # Check open request limit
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

    # Validate address ownership
    addr_result = await db.execute(
        select(Endereco).where(Endereco.id == body.endereco_id, Endereco.usuario_id == current_user.id)
    )
    if not addr_result.scalar_one_or_none():
        return error_response("NOT_FOUND", "Endereço não encontrado", field="endereco_id", status_code=404)

    # Validate category
    cat_result = await db.execute(select(Categoria).where(Categoria.id == body.categoria_id, Categoria.is_ativo == True))
    if not cat_result.scalar_one_or_none():
        return error_response("NOT_FOUND", "Categoria não encontrada", field="categoria_id", status_code=404)

    solicitacao = Solicitacao(
        cliente_id=current_user.id,
        categoria_id=body.categoria_id,
        titulo=body.titulo,
        descricao=body.descricao,
        endereco_id=body.endereco_id,
        urgencia=body.urgencia.value,
        status="ABERTA",
    )
    db.add(solicitacao)
    await db.commit()
    await db.refresh(solicitacao)
    return success_response(_request_to_dict(solicitacao), status_code=201)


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
        # Prestadores see their own proposals' requests
        query = select(Solicitacao).where(Solicitacao.status.in_(["ABERTA", "EM_NEGOCIACAO"]))
    else:
        # AMBOS - see their own requests
        query = select(Solicitacao).where(Solicitacao.cliente_id == current_user.id)

    if status:
        query = query.where(Solicitacao.status == status)
    if cursor:
        query = query.where(Solicitacao.criado_em < cursor)

    query = query.options(*_LOAD_OPTS).order_by(Solicitacao.criado_em.desc()).limit(limit + 1)
    result = await db.execute(query)
    items = result.scalars().all()

    has_more = len(items) > limit
    page = items[:limit]
    next_cursor = page[-1].criado_em.isoformat() if has_more and page else None

    return success_response(
        [_request_to_dict(s) for s in page],
        meta={"has_more": has_more, "next_cursor": next_cursor},
    )


@router.get("/available")
async def list_available_requests(
    categoria_id: Optional[str] = Query(None),
    urgencia: Optional[str] = Query(None),
    limit: int = Query(20, le=100),
    cursor: Optional[str] = Query(None),
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if current_user.tipo_usuario not in ("PRESTADOR", "AMBOS"):
        return error_response("FORBIDDEN", "Apenas prestadores podem ver solicitações disponíveis", status_code=403)

    query = select(Solicitacao).where(Solicitacao.status == "ABERTA")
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
    if cursor:
        query = query.where(Solicitacao.criado_em < cursor)

    query = query.options(*_LOAD_OPTS).order_by(Solicitacao.criado_em.desc()).limit(limit + 1)
    result = await db.execute(query)
    items = result.scalars().all()

    has_more = len(items) > limit
    page = items[:limit]
    next_cursor = page[-1].criado_em.isoformat() if has_more and page else None

    return success_response(
        [_request_to_dict(s) for s in page],
        meta={"has_more": has_more, "next_cursor": next_cursor},
    )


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

    # Only client or prestador can see
    if sol.cliente_id != current_user.id and current_user.tipo_usuario not in ("PRESTADOR", "AMBOS"):
        return error_response("FORBIDDEN", "Acesso negado", status_code=403)

    data = _request_to_dict(sol)

    # Se for prestador, indica se já enviou proposta ativa para esta solicitação
    if current_user.tipo_usuario in ("PRESTADOR", "AMBOS"):
        pres_result = await db.execute(
            select(Prestador).where(Prestador.usuario_id == current_user.id)
        )
        prestador = pres_result.scalar_one_or_none()
        if prestador:
            prop_result = await db.execute(
                select(Proposta).where(
                    Proposta.solicitacao_id == sol.id,
                    Proposta.prestador_id == prestador.id,
                    Proposta.status.in_(["ENVIADA", "CONTRAPROPOSTA"]),
                )
            )
            prop = prop_result.scalar_one_or_none()
            if prop:
                data["minha_proposta"] = {
                    "id": prop.id,
                    "status": prop.status,
                    "valor": float(prop.valor) if prop.valor else None,
                }

    return success_response(data)


@router.patch("/{request_id}/cancel")
async def cancel_request(
    request_id: str,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Solicitacao).where(Solicitacao.id == request_id))
    sol = result.scalar_one_or_none()
    if not sol:
        return error_response("NOT_FOUND", "Solicitação não encontrada", status_code=404)

    if sol.cliente_id != current_user.id:
        return error_response("FORBIDDEN", "Acesso negado", status_code=403)

    if sol.status not in ("ABERTA", "EM_NEGOCIACAO"):
        return error_response("INVALID_STATUS", "Solicitação não pode ser cancelada", status_code=400)

    sol.status = "CANCELADA"
    await db.commit()
    return success_response(_request_to_dict(sol))
