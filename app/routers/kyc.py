from fastapi import APIRouter, Depends, UploadFile, File, Form
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.core.database import get_db
from app.core.dependencies import get_current_user, get_current_admin
from app.models.models import Usuario, Verificacao, LogAtividade
from app.schemas.kyc import KYCSubmit, KYCReject
from app.core.responses import success_response, error_response
from app.services import storage
from app.services.notifications import notify

router = APIRouter()


async def _resolve_kyc_field(path: str | None) -> tuple[str | None, bool]:
    if not path:
        return None, False
    if storage.is_legacy_mock_url(path):
        return None, True
    return await storage.create_signed_url(path), False


async def _kyc_to_dict(v: Verificacao) -> dict:
    documento_url, reenvio_doc = await _resolve_kyc_field(v.documento_url)
    selfie_url, reenvio_selfie = await _resolve_kyc_field(v.selfie_url)
    return {
        "id": v.id,
        "usuario_id": v.usuario_id,
        "status": v.status,
        "documento_url": documento_url,
        "selfie_url": selfie_url,
        "reenvio_necessario": reenvio_doc or reenvio_selfie,
        "motivo_recusa": v.motivo_recusa,
        "criado_em": v.criado_em.isoformat() if v.criado_em else None,
    }


async def _log_kyc_action(db: AsyncSession, usuario_id: str, kyc_id: str, acao: str):
    db.add(LogAtividade(usuario_id=usuario_id, entidade="verificacao", entidade_id=kyc_id, acao=acao))


@router.post("/upload")
async def upload_kyc_file(
    tipo: str = Form(...),
    file: UploadFile = File(...),
    current_user: Usuario = Depends(get_current_user),
):
    if tipo not in ("documento", "selfie"):
        return error_response("INVALID_TIPO", "Tipo deve ser 'documento' ou 'selfie'", status_code=400, field="tipo")

    path = await storage.upload_file("kyc", current_user.id, file)
    return success_response({"path": path})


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

    # Reenvio: apaga os arquivos da tentativa anterior (recusada) no bucket
    previous = await db.execute(
        select(Verificacao)
        .where(Verificacao.usuario_id == current_user.id)
        .order_by(Verificacao.criado_em.desc())
    )
    prev = previous.scalars().first()
    if prev:
        await storage.delete_file("kyc", prev.documento_url)
        await storage.delete_file("kyc", prev.selfie_url)

    verificacao = Verificacao(
        usuario_id=current_user.id,
        status="PENDENTE",
        documento_url=body.documento_url,
        selfie_url=body.selfie_url,
    )
    db.add(verificacao)
    await db.commit()
    await db.refresh(verificacao)
    return success_response(await _kyc_to_dict(verificacao), status_code=201)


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


@router.get("/{kyc_id}")
async def get_kyc_detail(
    kyc_id: str,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Verificacao).where(Verificacao.id == kyc_id))
    verificacao = result.scalar_one_or_none()
    if not verificacao:
        return error_response("NOT_FOUND", "Verificação não encontrada", status_code=404)

    is_owner = verificacao.usuario_id == current_user.id
    if not is_owner and not current_user.is_admin:
        return error_response("FORBIDDEN", "Acesso negado", status_code=403)

    if current_user.is_admin and not is_owner:
        await _log_kyc_action(db, current_user.id, verificacao.id, "KYC_VISUALIZADO")
        await db.commit()

    return success_response(await _kyc_to_dict(verificacao))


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

    notify(
        db, verificacao.usuario_id, "KYC_APROVADO", "Identidade verificada",
        "Sua verificação foi aprovada. Você já pode enviar propostas.",
        "verificacao", verificacao.id,
    )
    await _log_kyc_action(db, admin.id, verificacao.id, "KYC_APROVADO")
    await db.commit()
    await db.refresh(verificacao)
    return success_response(await _kyc_to_dict(verificacao))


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
    notify(
        db, verificacao.usuario_id, "KYC_RECUSADO", "Verificação recusada",
        f"Motivo: {body.motivo}. Envie os documentos novamente.",
        "verificacao", verificacao.id,
    )
    await _log_kyc_action(db, admin.id, verificacao.id, "KYC_RECUSADO")
    await db.commit()
    await db.refresh(verificacao)
    return success_response(await _kyc_to_dict(verificacao))
