from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from typing import Optional
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.models import Usuario, Carteira, MovimentoCarteira
from app.core.responses import success_response, error_response

router = APIRouter()


@router.get("")
async def get_wallet(
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Carteira).where(Carteira.usuario_id == current_user.id))
    wallet = result.scalar_one_or_none()
    if not wallet:
        return error_response("NOT_FOUND", "Carteira não encontrada", status_code=404)

    return success_response(
        {
            "saldo": float(wallet.saldo or 0),
            "saldo_bloqueado": float(wallet.saldo_bloqueado or 0),
        }
    )


@router.get("/statement")
async def get_statement(
    limit: int = Query(20, le=100),
    cursor: Optional[str] = Query(None),
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    wallet_result = await db.execute(select(Carteira).where(Carteira.usuario_id == current_user.id))
    wallet = wallet_result.scalar_one_or_none()
    if not wallet:
        return error_response("NOT_FOUND", "Carteira não encontrada", status_code=404)

    query = select(MovimentoCarteira).where(MovimentoCarteira.carteira_id == wallet.id)
    if cursor:
        query = query.where(MovimentoCarteira.criado_em < cursor)
    query = query.order_by(MovimentoCarteira.criado_em.desc()).limit(limit + 1)

    result = await db.execute(query)
    items = result.scalars().all()
    has_more = len(items) > limit
    page = items[:limit]
    next_cursor = page[-1].criado_em.isoformat() if has_more and page else None

    def _mov_to_dict(m: MovimentoCarteira) -> dict:
        return {
            "id": m.id,
            "tipo": m.tipo,
            "valor": float(m.valor) if m.valor else None,
            "saldo_apos": float(m.saldo_apos) if m.saldo_apos else None,
            "descricao": m.descricao,
            "criado_em": m.criado_em.isoformat() if m.criado_em else None,
        }

    return success_response(
        [_mov_to_dict(m) for m in page],
        meta={"has_more": has_more, "next_cursor": next_cursor},
    )
