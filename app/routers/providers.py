from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from typing import Optional
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.models import Usuario, Prestador
from app.schemas.providers import UpdateProviderRequest
from app.core.responses import success_response, error_response

router = APIRouter()


def _prestador_to_dict(p: Prestador) -> dict:
    return {
        "id": p.id,
        "usuario_id": p.usuario_id,
        "descricao": p.descricao,
        "avaliacao": float(p.avaliacao) if p.avaliacao else 0,
        "total_avaliacoes": p.total_avaliacoes,
        "total_servicos": p.total_servicos,
        "taxa_cancelamento": float(p.taxa_cancelamento) if p.taxa_cancelamento else 0,
        "tempo_resposta_minutos": p.tempo_resposta_minutos,
        "is_ativo": p.is_ativo,
    }


@router.get("/me")
async def get_my_provider_profile(
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if current_user.tipo_usuario not in ("PRESTADOR", "AMBOS"):
        return error_response("FORBIDDEN", "Usuário não é prestador", status_code=403)

    result = await db.execute(select(Prestador).where(Prestador.usuario_id == current_user.id))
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
    categoria_id: Optional[str] = Query(None),
    cidade: Optional[str] = Query(None),
    avaliacao_min: Optional[float] = Query(None),
    limit: int = Query(20, le=100),
    cursor: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
):
    query = select(Prestador).where(Prestador.is_ativo == True)

    if avaliacao_min is not None:
        query = query.where(Prestador.avaliacao >= avaliacao_min)

    if cursor:
        query = query.where(Prestador.criado_em < cursor)

    query = query.order_by(Prestador.avaliacao.desc()).limit(limit + 1)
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
    result = await db.execute(select(Prestador).where(Prestador.id == provider_id))
    prestador = result.scalar_one_or_none()
    if not prestador:
        return error_response("NOT_FOUND", "Prestador não encontrado", status_code=404)
    return success_response(_prestador_to_dict(prestador))
