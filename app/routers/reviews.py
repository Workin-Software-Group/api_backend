from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from sqlalchemy.orm import selectinload
from typing import Optional
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.models import Usuario, Prestador, OrdemServico, Avaliacao
from app.schemas.reviews import ReviewCreate
from app.core.responses import success_response, error_response

router = APIRouter()


def _review_to_dict(r: Avaliacao) -> dict:
    return {
        "id": r.id,
        "nota": r.nota,
        "comentario": r.comentario,
        "tipo_avaliacao": r.tipo_avaliacao,
        "avaliador_id": r.avaliador_id,
        "avaliado_id": r.avaliado_id,
        "avaliador": {
            "id": r.avaliador.id,
            "nome": r.avaliador.nome,
            "foto_perfil": r.avaliador.foto_perfil,
        }
        if r.avaliador
        else None,
        "criado_em": r.criado_em.isoformat() if r.criado_em else None,
    }


@router.post("", status_code=201)
async def create_review(
    body: ReviewCreate,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if body.nota < 1 or body.nota > 5:
        return error_response("INVALID_RATING", "Nota deve ser entre 1 e 5", field="nota", status_code=400)

    order_result = await db.execute(select(OrdemServico).where(OrdemServico.id == body.ordem_servico_id))
    order = order_result.scalar_one_or_none()
    if not order:
        return error_response("NOT_FOUND", "Ordem de serviço não encontrada", status_code=404)

    if order.status != "FINALIZADO":
        return error_response("INVALID_STATUS", "Avaliação só pode ser feita após finalização", status_code=400)

    pres_result = await db.execute(select(Prestador).where(Prestador.usuario_id == current_user.id))
    prestador = pres_result.scalar_one_or_none()

    is_client = order.cliente_id == current_user.id
    is_provider = prestador and order.prestador_id == prestador.id

    if not is_client and not is_provider:
        return error_response("FORBIDDEN", "Acesso negado", status_code=403)

    if is_client:
        tipo = "CLIENTE_AVALIA_PRESTADOR"
        # Find provider user_id
        pres_order = await db.execute(select(Prestador).where(Prestador.id == order.prestador_id))
        pres_obj = pres_order.scalar_one_or_none()
        avaliado_id = pres_obj.usuario_id if pres_obj else None
    else:
        tipo = "PRESTADOR_AVALIA_CLIENTE"
        avaliado_id = order.cliente_id

    # Check if already reviewed
    existing = await db.execute(
        select(Avaliacao).where(
            Avaliacao.ordem_servico_id == body.ordem_servico_id,
            Avaliacao.tipo_avaliacao == tipo,
        )
    )
    if existing.scalar_one_or_none():
        return error_response("ALREADY_REVIEWED", "Avaliação já enviada para esta ordem", status_code=409)

    avaliacao = Avaliacao(
        ordem_servico_id=body.ordem_servico_id,
        avaliador_id=current_user.id,
        avaliado_id=avaliado_id,
        tipo_avaliacao=tipo,
        nota=body.nota,
        comentario=body.comentario,
    )
    db.add(avaliacao)

    # Update provider rating if client is reviewing
    if tipo == "CLIENTE_AVALIA_PRESTADOR":
        pres_order_obj = await db.execute(select(Prestador).where(Prestador.id == order.prestador_id))
        pres_to_update = pres_order_obj.scalar_one_or_none()
        if pres_to_update:
            total = pres_to_update.total_avaliacoes or 0
            avg = float(pres_to_update.avaliacao or 0)
            new_avg = (avg * total + body.nota) / (total + 1)
            pres_to_update.avaliacao = round(new_avg, 2)
            pres_to_update.total_avaliacoes = total + 1

    await db.commit()
    await db.refresh(avaliacao)
    return success_response(_review_to_dict(avaliacao), status_code=201)


@router.get("/provider/{prestador_id}")
async def get_provider_reviews(
    prestador_id: str,
    limit: int = Query(20, le=100),
    cursor: Optional[str] = Query(None),
    db: AsyncSession = Depends(get_db),
):
    # Find provider orders
    orders_result = await db.execute(
        select(OrdemServico.id).where(OrdemServico.prestador_id == prestador_id)
    )
    order_ids = [r for r in orders_result.scalars().all()]

    query = select(Avaliacao).where(
        Avaliacao.ordem_servico_id.in_(order_ids),
        Avaliacao.tipo_avaliacao == "CLIENTE_AVALIA_PRESTADOR",
    )
    if cursor:
        query = query.where(Avaliacao.criado_em < cursor)
    query = (
        query.options(selectinload(Avaliacao.avaliador))
        .order_by(Avaliacao.criado_em.desc())
        .limit(limit + 1)
    )

    result = await db.execute(query)
    items = result.scalars().all()
    has_more = len(items) > limit
    page = items[:limit]
    next_cursor = page[-1].criado_em.isoformat() if has_more and page else None

    dist = {str(i): 0 for i in range(1, 6)}
    for review in items:
        dist[str(review.nota)] = dist.get(str(review.nota), 0) + 1

    return success_response(
        {
            "reviews": [_review_to_dict(r) for r in page],
            "summary": {
                "total": len(items),
                "distribuicao_notas": dist,
            },
        },
        meta={"has_more": has_more, "next_cursor": next_cursor},
    )


@router.get("/order/{ordem_id}")
async def get_order_reviews(
    ordem_id: str,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    order_result = await db.execute(select(OrdemServico).where(OrdemServico.id == ordem_id))
    order = order_result.scalar_one_or_none()
    if not order:
        return error_response("NOT_FOUND", "Ordem de serviço não encontrada", status_code=404)

    pres_result = await db.execute(select(Prestador).where(Prestador.usuario_id == current_user.id))
    prestador = pres_result.scalar_one_or_none()
    is_owner = order.cliente_id == current_user.id or (prestador and order.prestador_id == prestador.id)
    if not is_owner:
        return error_response("FORBIDDEN", "Acesso negado", status_code=403)

    result = await db.execute(select(Avaliacao).where(Avaliacao.ordem_servico_id == ordem_id))
    reviews = result.scalars().all()
    return success_response([_review_to_dict(r) for r in reviews])
