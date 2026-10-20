from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_admin
from app.core.responses import error_response, success_response
from app.models.models import LogAtividade, Usuario, Verificacao
from app.schemas.admin import AdminReasonRequest
from app.services import storage
from app.services.admin import iso, log_admin_action, notify, paginate

router = APIRouter()


async def _kyc_dict(v: Verificacao, with_urls: bool) -> dict:
    data = {
        "id": v.id,
        "usuario_id": v.usuario_id,
        "status": v.status,
        "motivo_recusa": v.motivo_recusa,
        "reenvio_necessario": storage.is_legacy_mock_url(v.documento_url) or storage.is_legacy_mock_url(v.selfie_url),
        "criado_em": iso(v.criado_em),
    }
    if with_urls:
        data["documento_url"] = None if storage.is_legacy_mock_url(v.documento_url) else (
            await storage.create_signed_url(v.documento_url) if v.documento_url else None
        )
        data["selfie_url"] = None if storage.is_legacy_mock_url(v.selfie_url) else (
            await storage.create_signed_url(v.selfie_url) if v.selfie_url else None
        )
    return data


@router.get("/kyc/pending")
async def list_pending_kyc(
    limit: int = Query(20, le=100),
    cursor: Optional[str] = Query(None),
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    query = select(Verificacao).where(Verificacao.status == "PENDENTE")
    # Fila: mais antigos primeiro.
    page, meta = await paginate(db, query, Verificacao.criado_em, limit, cursor, ascending=True)

    if page:
        db.add(LogAtividade(
            usuario_id=admin.id,
            entidade="verificacao",
            acao="KYC_LISTA_VISUALIZADA",
            dados={"ids": [v.id for v in page]},
        ))
        await db.commit()

    return success_response([await _kyc_dict(v, with_urls=True) for v in page], meta=meta)


@router.get("/kyc")
async def list_kyc(
    status: Optional[str] = Query(None, description="PENDENTE, APROVADO ou RECUSADO"),
    usuario_id: Optional[str] = Query(None),
    limit: int = Query(20, le=100),
    cursor: Optional[str] = Query(None),
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    # Histórico sem URLs dos documentos: para vê-los use GET /kyc/{id}, que registra o acesso.
    query = select(Verificacao)
    if status:
        query = query.where(Verificacao.status == status)
    if usuario_id:
        query = query.where(Verificacao.usuario_id == usuario_id)
    page, meta = await paginate(db, query, Verificacao.criado_em, limit, cursor)
    return success_response([await _kyc_dict(v, with_urls=False) for v in page], meta=meta)


@router.patch("/kyc/{kyc_id}/revoke")
async def revoke_kyc(
    kyc_id: str,
    body: AdminReasonRequest,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Verificacao).where(Verificacao.id == kyc_id).with_for_update())
    verificacao = result.scalar_one_or_none()
    if not verificacao:
        return error_response("NOT_FOUND", "Verificação não encontrada", status_code=404)
    if verificacao.status != "APROVADO":
        return error_response("INVALID_STATUS", "Só é possível revogar uma verificação aprovada", status_code=400)

    verificacao.status = "RECUSADO"
    verificacao.motivo_recusa = body.motivo

    user = (await db.execute(select(Usuario).where(Usuario.id == verificacao.usuario_id))).scalar_one_or_none()
    if user:
        user.is_verificado = False

    log_admin_action(
        db, admin, "verificacao", verificacao.id, "ADMIN_KYC_REVOGADO", body.motivo,
        {"status": "APROVADO"}, {"status": "RECUSADO"},
    )
    notify(
        db, verificacao.usuario_id, "Sua verificação de identidade foi revogada", body.motivo,
        "verificacao", verificacao.id, tipo="KYC_RECUSADO",
    )
    await db.commit()
    return success_response(await _kyc_dict(verificacao, with_urls=False))
