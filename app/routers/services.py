from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from typing import Optional
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.core.config import settings
from app.models.models import Usuario, Prestador, Servico, Categoria
from app.schemas.services import ServiceCreate, ServiceUpdate
from app.core.responses import success_response, error_response

router = APIRouter()


def _service_to_dict(s: Servico) -> dict:
    return {
        "id": s.id,
        "titulo": s.titulo,
        "descricao": s.descricao,
        "preco_base": float(s.preco_base) if s.preco_base else None,
        "is_ativo": s.is_ativo,
        "categoria_id": s.categoria_id,
        "prestador_id": s.prestador_id,
        "criado_em": s.criado_em.isoformat() if s.criado_em else None,
    }


@router.get("")
async def list_services(
    categoria_id: Optional[str] = Query(None),
    prestador_id: Optional[str] = Query(None),
    preco_min: Optional[float] = Query(None),
    preco_max: Optional[float] = Query(None),
    limit: int = Query(20, le=100),
    cursor: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
):
    query = select(Servico).where(Servico.is_ativo == True)
    if categoria_id:
        query = query.where(Servico.categoria_id == categoria_id)
    if prestador_id:
        query = query.where(Servico.prestador_id == prestador_id)
    if preco_min is not None:
        query = query.where(Servico.preco_base >= preco_min)
    if preco_max is not None:
        query = query.where(Servico.preco_base <= preco_max)
    if cursor:
        query = query.where(Servico.criado_em < cursor)

    query = query.order_by(Servico.criado_em.desc()).limit(limit + 1)
    result = await db.execute(query)
    items = result.scalars().all()

    has_more = len(items) > limit
    page = items[:limit]
    next_cursor = page[-1].criado_em.isoformat() if has_more and page else None

    return success_response(
        [_service_to_dict(s) for s in page],
        meta={"has_more": has_more, "next_cursor": next_cursor},
    )


@router.get("/{service_id}")
async def get_service(service_id: str, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Servico).where(Servico.id == service_id))
    svc = result.scalar_one_or_none()
    if not svc:
        return error_response("NOT_FOUND", "Serviço não encontrado", status_code=404)
    return success_response(_service_to_dict(svc))


@router.post("", status_code=201)
async def create_service(
    body: ServiceCreate,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if current_user.tipo_usuario not in ("PRESTADOR", "AMBOS"):
        return error_response("FORBIDDEN", "Apenas prestadores podem criar serviços", status_code=403)

    result = await db.execute(select(Prestador).where(Prestador.usuario_id == current_user.id))
    prestador = result.scalar_one_or_none()
    if not prestador:
        return error_response("NOT_FOUND", "Perfil de prestador não encontrado", status_code=404)

    # Check service limit
    count_result = await db.execute(
        select(func.count()).select_from(Servico).where(
            Servico.prestador_id == prestador.id, Servico.is_ativo == True
        )
    )
    count = count_result.scalar()
    if count >= settings.MAX_SERVICES_PER_PROVIDER:
        return error_response(
            "SERVICE_LIMIT_REACHED",
            f"Limite de {settings.MAX_SERVICES_PER_PROVIDER} serviços atingido",
            status_code=400,
        )

    # Check category
    cat_result = await db.execute(select(Categoria).where(Categoria.id == body.categoria_id, Categoria.is_ativo == True))
    if not cat_result.scalar_one_or_none():
        return error_response("NOT_FOUND", "Categoria não encontrada", status_code=404)

    svc = Servico(
        prestador_id=prestador.id,
        categoria_id=body.categoria_id,
        titulo=body.titulo,
        descricao=body.descricao,
        preco_base=body.preco_base,
    )
    db.add(svc)
    prestador.total_servicos = (prestador.total_servicos or 0) + 1
    await db.commit()
    await db.refresh(svc)
    return success_response(_service_to_dict(svc), status_code=201)


@router.put("/{service_id}")
async def update_service(
    service_id: str,
    body: ServiceUpdate,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Servico).where(Servico.id == service_id))
    svc = result.scalar_one_or_none()
    if not svc:
        return error_response("NOT_FOUND", "Serviço não encontrado", status_code=404)

    # Verify ownership
    pres_result = await db.execute(select(Prestador).where(Prestador.usuario_id == current_user.id))
    prestador = pres_result.scalar_one_or_none()
    if not prestador or svc.prestador_id != prestador.id:
        return error_response("FORBIDDEN", "Acesso negado", status_code=403)

    for field, value in body.model_dump(exclude_none=True).items():
        setattr(svc, field, value)

    await db.commit()
    await db.refresh(svc)
    return success_response(_service_to_dict(svc))


@router.delete("/{service_id}")
async def delete_service(
    service_id: str,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Servico).where(Servico.id == service_id))
    svc = result.scalar_one_or_none()
    if not svc:
        return error_response("NOT_FOUND", "Serviço não encontrado", status_code=404)

    pres_result = await db.execute(select(Prestador).where(Prestador.usuario_id == current_user.id))
    prestador = pres_result.scalar_one_or_none()
    if not prestador or svc.prestador_id != prestador.id:
        return error_response("FORBIDDEN", "Acesso negado", status_code=403)

    svc.is_ativo = False
    await db.commit()
    return success_response({"message": "Serviço desativado com sucesso"})
