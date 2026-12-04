"""Fila de certificados para o gestor. A tela do painel consome estas rotas depois."""
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import get_db
from app.core.dependencies import get_current_admin
from app.core.responses import error_response, success_response
from app.models.models import Certificado, Usuario
from app.routers.certificados import marcar_substituido, para_resposta
from app.schemas.admin import AdminReasonRequest
from app.services import storage
from app.services.admin import iso, log_admin_action, notify, paginate

router = APIRouter()

_STATUS = {"PENDENTE", "APROVADO", "RECUSADO", "SUBSTITUIDO"}


def _nome(certificado: Certificado) -> str:
    categoria = certificado.categoria
    nome = categoria.nome.strip() if categoria and categoria.nome else ""
    if len(nome) > 120:
        nome = nome[:117] + "..."
    return nome or "serviço"


def _opcoes():
    return (
        selectinload(Certificado.prestador),
        selectinload(Certificado.categoria),
    )


async def para_admin(certificado: Certificado, *, with_url: bool) -> dict:
    data = await para_resposta(certificado, with_url=False)
    prestador = certificado.prestador
    data["usuario_id"] = prestador.usuario_id if prestador else None
    data["revisado_em"] = iso(certificado.revisado_em)
    if with_url:
        path = certificado.arquivo_url
        data["arquivo_url"] = None if not path or storage.is_legacy_mock_url(path) else (
            await storage.create_signed_url(path)
        )
    return data


@router.get("/certificados")
async def listar_certificados(
    status: Optional[str] = Query(None, description="PENDENTE, APROVADO, RECUSADO ou SUBSTITUIDO"),
    prestador_id: Optional[str] = Query(None),
    limit: int = Query(20, ge=1, le=100),
    cursor: Optional[str] = Query(None),
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    if status and status not in _STATUS:
        return error_response("INVALID_STATUS", "Status de certificado inválido", field="status")

    query = select(Certificado).options(*_opcoes())
    if status:
        query = query.where(Certificado.status == status)
    if prestador_id:
        query = query.where(Certificado.prestador_id == prestador_id)
    page, meta = await paginate(db, query, Certificado.criado_em, limit, cursor)
    return success_response([await para_admin(item, with_url=False) for item in page], meta=meta)


@router.get("/certificados/{certificado_id}")
async def detalhe_certificado(
    certificado_id: str,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    certificado = (
        await db.execute(
            select(Certificado).where(Certificado.id == certificado_id).options(*_opcoes())
        )
    ).scalar_one_or_none()
    if not certificado:
        return error_response("NOT_FOUND", "Certificado não encontrado", status_code=404)

    log_admin_action(db, admin, "certificado", certificado.id, "ADMIN_CERTIFICADO_VISUALIZADO")
    await db.commit()
    return success_response(await para_admin(certificado, with_url=True))


async def _pendente(db: AsyncSession, certificado_id: str):
    certificado = (
        await db.execute(
            select(Certificado)
            .where(Certificado.id == certificado_id)
            .options(*_opcoes())
            .with_for_update()
        )
    ).scalar_one_or_none()
    if not certificado:
        return None, error_response("NOT_FOUND", "Certificado não encontrado", status_code=404)
    if certificado.status != "PENDENTE":
        return None, error_response("INVALID_STATUS", "Certificado não está pendente", status_code=400)
    return certificado, None


@router.patch("/certificados/{certificado_id}/approve")
async def aprovar_certificado(
    certificado_id: str,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    certificado, erro = await _pendente(db, certificado_id)
    if erro:
        return erro

    anteriores = (
        await db.execute(
            select(Certificado).where(
                Certificado.prestador_id == certificado.prestador_id,
                Certificado.categoria_id == certificado.categoria_id,
                Certificado.status == "APROVADO",
                Certificado.id != certificado.id,
            )
        )
    ).scalars().all()
    marcar_substituido(anteriores, certificado.id)
    await db.flush()

    certificado.status = "APROVADO"
    certificado.motivo_recusa = None
    certificado.revisado_por = admin.id
    certificado.revisado_em = datetime.now()
    nome = _nome(certificado)
    log_admin_action(
        db, admin, "certificado", certificado.id, "ADMIN_CERTIFICADO_APROVADO",
        antes={"status": "PENDENTE"}, depois={"status": "APROVADO"},
    )
    prestador = certificado.prestador
    if prestador:
        notify(
            db, prestador.usuario_id,
            f"Certificado de {nome} aprovado",
            f"Seu certificado de {nome} foi aprovado. O selo já aparece no seu perfil.",
            "certificado", certificado.id, tipo="CERTIFICADO_APROVADO",
        )
    await db.commit()
    return success_response(await para_admin(certificado, with_url=False))


@router.patch("/certificados/{certificado_id}/reject")
async def recusar_certificado(
    certificado_id: str,
    body: AdminReasonRequest,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    motivo = body.motivo.strip()
    if len(motivo) < 3:
        return error_response(
            "INVALID_REASON",
            "Informe um motivo com pelo menos 3 caracteres",
            field="motivo",
        )

    certificado, erro = await _pendente(db, certificado_id)
    if erro:
        return erro

    certificado.status = "RECUSADO"
    certificado.motivo_recusa = motivo
    certificado.revisado_por = admin.id
    certificado.revisado_em = datetime.now()
    nome = _nome(certificado)
    log_admin_action(
        db, admin, "certificado", certificado.id, "ADMIN_CERTIFICADO_RECUSADO", motivo,
        antes={"status": "PENDENTE"}, depois={"status": "RECUSADO"},
    )
    prestador = certificado.prestador
    if prestador:
        notify(
            db, prestador.usuario_id,
            f"Certificado de {nome} recusado",
            f"Seu certificado de {nome} foi recusado. Motivo: {certificado.motivo_recusa}.",
            "certificado", certificado.id, tipo="CERTIFICADO_RECUSADO",
        )
    await db.commit()
    return success_response(await para_admin(certificado, with_url=False))
