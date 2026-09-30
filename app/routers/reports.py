from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.models import Usuario, Prestador, Denuncia
from app.schemas.reports import ReportCreate
from app.core.responses import success_response, error_response

router = APIRouter()


@router.post("", status_code=201)
async def create_report(
    body: ReportCreate,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Prestador).where(Prestador.id == body.prestador_id))
    prestador = result.scalar_one_or_none()
    if not prestador:
        return error_response("NOT_FOUND", "Prestador não encontrado", status_code=404)

    if prestador.usuario_id == current_user.id:
        return error_response("INVALID_REPORT", "Você não pode denunciar o próprio perfil", status_code=400)

    existing = await db.execute(
        select(Denuncia).where(
            Denuncia.denunciante_id == current_user.id,
            Denuncia.prestador_id == prestador.id,
            Denuncia.status == "PENDENTE",
        )
    )
    if existing.scalars().first():
        return error_response("REPORT_EXISTS", "Você já denunciou este perfil. Estamos analisando.", status_code=409)

    denuncia = Denuncia(
        denunciante_id=current_user.id,
        prestador_id=prestador.id,
        motivo=body.motivo.value,
        descricao=(body.descricao or "").strip() or None,
    )
    db.add(denuncia)
    await db.commit()
    await db.refresh(denuncia)
    return success_response(
        {"id": denuncia.id, "status": denuncia.status, "motivo": denuncia.motivo},
        status_code=201,
    )
