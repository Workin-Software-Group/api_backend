from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.core.database import get_db
from app.core.dependencies import get_current_user, get_current_admin
from app.models.models import Usuario, Verificacao
from app.schemas.kyc import KYCSubmit, KYCReject
from app.core.responses import success_response, error_response

router = APIRouter()


def _kyc_to_dict(v: Verificacao) -> dict:
    return {
        "id": v.id,
        "usuario_id": v.usuario_id,
        "status": v.status,
        "documento_url": v.documento_url,
        "selfie_url": v.selfie_url,
        "motivo_recusa": v.motivo_recusa,
        "criado_em": v.criado_em.isoformat() if v.criado_em else None,
    }


@router.post("/submit", status_code=201)
async def submit_kyc(
    body: KYCSubmit,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Check for pending/approved
    existing = await db.execute(
        select(Verificacao).where(
            Verificacao.usuario_id == current_user.id,
            Verificacao.status.in_(["PENDENTE", "APROVADO"]),
        )
    )
    if existing.scalar_one_or_none():
        return error_response("KYC_EXISTS", "Verificação já enviada ou aprovada", status_code=409)

    verificacao = Verificacao(
        usuario_id=current_user.id,
        status="PENDENTE",
        documento_url=body.documento_url,
        selfie_url=body.selfie_url,
    )
    db.add(verificacao)
    await db.commit()
    await db.refresh(verificacao)
    return success_response(_kyc_to_dict(verificacao), status_code=201)


@router.get("/status")
async def get_kyc_status(
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Verificacao)
        .where(Verificacao.usuario_id == current_user.id)
        .order_by(Verificacao.criado_em.desc())
    )
    verificacao = result.scalars().first()
    if not verificacao:
        # Fallback: se o campo no usuário já está marcado como verificado, honra isso
        status = "APROVADO" if current_user.is_verificado else "NAO_ENVIADO"
        return success_response({"status": status, "criado_em": None})
    return success_response({"status": verificacao.status, "criado_em": verificacao.criado_em.isoformat() if verificacao.criado_em else None})


@router.patch("/{kyc_id}/approve")
async def approve_kyc(
    kyc_id: str,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Verificacao).where(Verificacao.id == kyc_id))
    verificacao = result.scalar_one_or_none()
    if not verificacao:
        return error_response("NOT_FOUND", "Verificação não encontrada", status_code=404)

    if verificacao.status != "PENDENTE":
        return error_response("INVALID_STATUS", "Verificação não está pendente", status_code=400)

    verificacao.status = "APROVADO"

    # Mark user as verified
    user_result = await db.execute(select(Usuario).where(Usuario.id == verificacao.usuario_id))
    user = user_result.scalar_one_or_none()
    if user:
        user.is_verificado = True

    await db.commit()
    await db.refresh(verificacao)
    return success_response(_kyc_to_dict(verificacao))


@router.patch("/{kyc_id}/reject")
async def reject_kyc(
    kyc_id: str,
    body: KYCReject,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Verificacao).where(Verificacao.id == kyc_id))
    verificacao = result.scalar_one_or_none()
    if not verificacao:
        return error_response("NOT_FOUND", "Verificação não encontrada", status_code=404)

    if verificacao.status != "PENDENTE":
        return error_response("INVALID_STATUS", "Verificação não está pendente", status_code=400)

    verificacao.status = "RECUSADO"
    verificacao.motivo_recusa = body.motivo
    await db.commit()
    await db.refresh(verificacao)
    return success_response(_kyc_to_dict(verificacao))
