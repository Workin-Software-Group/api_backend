from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from typing import Optional
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.core.config import settings
from app.models.models import Usuario, Prestador, PortfolioMidia
from app.schemas.portfolio import PortfolioCreate
from app.core.responses import success_response, error_response
import uuid

router = APIRouter()


def _midia_to_dict(m: PortfolioMidia) -> dict:
    return {
        "id": m.id,
        "tipo": m.tipo,
        "url": m.url,
        "descricao": m.descricao,
        "criado_em": m.criado_em.isoformat() if m.criado_em else None,
    }


@router.get("/portfolio/{prestador_id}")
async def get_portfolio(prestador_id: str, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(PortfolioMidia)
        .join(PortfolioMidia.prestador)
        .join(Prestador.usuario)
        .where(
            PortfolioMidia.prestador_id == prestador_id,
            Prestador.is_ativo == True,
            Usuario.is_ativo == True,
        )
        .order_by(PortfolioMidia.criado_em.desc())
    )
    midias = result.scalars().all()
    return success_response([_midia_to_dict(m) for m in midias])


@router.post("/portfolio", status_code=201)
async def add_portfolio(
    body: PortfolioCreate,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if current_user.tipo_usuario not in ("PRESTADOR", "AMBOS"):
        return error_response("FORBIDDEN", "Apenas prestadores podem gerenciar portfólio", status_code=403)

    result = await db.execute(select(Prestador).where(Prestador.usuario_id == current_user.id))
    prestador = result.scalar_one_or_none()
    if not prestador:
        return error_response("NOT_FOUND", "Perfil de prestador não encontrado", status_code=404)

    count_result = await db.execute(
        select(func.count()).select_from(PortfolioMidia).where(PortfolioMidia.prestador_id == prestador.id)
    )
    count = count_result.scalar()
    if count >= settings.MAX_PORTFOLIO_MEDIA:
        return error_response(
            "PORTFOLIO_LIMIT_REACHED",
            f"Limite de {settings.MAX_PORTFOLIO_MEDIA} mídias atingido",
            status_code=400,
        )

    midia = PortfolioMidia(
        prestador_id=prestador.id,
        tipo=body.tipo.value,
        url=body.url,
        descricao=body.descricao,
    )
    db.add(midia)
    await db.commit()
    await db.refresh(midia)
    return success_response(_midia_to_dict(midia), status_code=201)


@router.delete("/portfolio/{midia_id}")
async def delete_portfolio(
    midia_id: str,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    pres_result = await db.execute(select(Prestador).where(Prestador.usuario_id == current_user.id))
    prestador = pres_result.scalar_one_or_none()
    if not prestador:
        return error_response("FORBIDDEN", "Acesso negado", status_code=403)

    result = await db.execute(
        select(PortfolioMidia).where(
            PortfolioMidia.id == midia_id, PortfolioMidia.prestador_id == prestador.id
        )
    )
    midia = result.scalar_one_or_none()
    if not midia:
        return error_response("NOT_FOUND", "Mídia não encontrada", status_code=404)

    await db.delete(midia)
    await db.commit()
    return success_response({"message": "Mídia removida com sucesso"})


@router.post("/upload")
async def upload_file(current_user: Usuario = Depends(get_current_user)):
    # Mock upload - in production would upload to S3 and return real URL
    file_id = str(uuid.uuid4())
    mock_url = f"{settings.STORAGE_DOMAIN}/uploads/{current_user.id}/{file_id}"
    return success_response({"url": mock_url, "file_id": file_id})
