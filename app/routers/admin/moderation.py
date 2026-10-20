from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_admin
from app.core.responses import error_response, success_response
from app.models.models import Avaliacao, Denuncia, OrdemServico, PortfolioMidia, Prestador, Servico, Usuario
from app.schemas.admin import ReportDecisionEnum, ReportResolveRequest, ServiceStatusRequest
from app.services import storage
from app.services.admin import iso, log_admin_action, money, notify, paginate
from app.services.reviews import recalcular_avaliacao_prestador

router = APIRouter()


def _denuncia_dict(d: Denuncia) -> dict:
    return {
        "id": d.id,
        "denunciante_id": d.denunciante_id,
        "prestador_id": d.prestador_id,
        "motivo": d.motivo,
        "descricao": d.descricao,
        "status": d.status,
        "observacao": d.observacao,
        "resolvido_por": d.resolvido_por,
        "resolvido_em": iso(d.resolvido_em),
        "criado_em": iso(d.criado_em),
    }


def _avaliacao_dict(a: Avaliacao) -> dict:
    return {
        "id": a.id,
        "ordem_servico_id": a.ordem_servico_id,
        "avaliador_id": a.avaliador_id,
        "avaliado_id": a.avaliado_id,
        "tipo_avaliacao": a.tipo_avaliacao,
        "nota": a.nota,
        "comentario": a.comentario,
        "criado_em": iso(a.criado_em),
    }


# --- Denúncias ---

@router.get("/reports")
async def list_reports(
    status: Optional[str] = Query(None, description="PENDENTE, PROCEDENTE ou IMPROCEDENTE"),
    prestador_id: Optional[str] = Query(None),
    motivo: Optional[str] = Query(None),
    limit: int = Query(20, le=100),
    cursor: Optional[str] = Query(None),
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    query = select(Denuncia)
    if status:
        query = query.where(Denuncia.status == status)
    if prestador_id:
        query = query.where(Denuncia.prestador_id == prestador_id)
    if motivo:
        query = query.where(Denuncia.motivo == motivo)
    page, meta = await paginate(db, query, Denuncia.criado_em, limit, cursor)
    return success_response([_denuncia_dict(d) for d in page], meta=meta)


@router.get("/reports/{report_id}")
async def get_report(
    report_id: str,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    denuncia = (await db.execute(select(Denuncia).where(Denuncia.id == report_id))).scalar_one_or_none()
    if not denuncia:
        return error_response("NOT_FOUND", "Denúncia não encontrada", status_code=404)

    prestador = (await db.execute(select(Prestador).where(Prestador.id == denuncia.prestador_id))).scalar_one_or_none()
    denunciante = (await db.execute(select(Usuario).where(Usuario.id == denuncia.denunciante_id))).scalar_one_or_none()
    outras = (
        await db.execute(
            select(Denuncia)
            .where(Denuncia.prestador_id == denuncia.prestador_id, Denuncia.id != denuncia.id)
            .order_by(Denuncia.criado_em.desc())
            .limit(20)
        )
    ).scalars().all()

    data = _denuncia_dict(denuncia)
    data.update(
        {
            "prestador": {
                "id": prestador.id,
                "usuario_id": prestador.usuario_id,
                "is_ativo": prestador.is_ativo,
                "avaliacao": money(prestador.avaliacao),
            }
            if prestador
            else None,
            "denunciante": {"id": denunciante.id, "nome": denunciante.nome, "email": denunciante.email}
            if denunciante
            else None,
            "outras_denuncias_do_prestador": [_denuncia_dict(d) for d in outras],
        }
    )
    return success_response(data)


@router.patch("/reports/{report_id}/resolve")
async def resolve_report(
    report_id: str,
    body: ReportResolveRequest,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    denuncia = (
        await db.execute(select(Denuncia).where(Denuncia.id == report_id).with_for_update())
    ).scalar_one_or_none()
    if not denuncia:
        return error_response("NOT_FOUND", "Denúncia não encontrada", status_code=404)
    if denuncia.status != "PENDENTE":
        return error_response("ALREADY_RESOLVED", "Denúncia já foi analisada", status_code=400)

    denuncia.status = body.decisao.value
    denuncia.observacao = body.observacao
    denuncia.resolvido_por = admin.id
    denuncia.resolvido_em = datetime.utcnow()

    prestador_suspenso = False
    if body.suspender_prestador:
        prestador = (
            await db.execute(select(Prestador).where(Prestador.id == denuncia.prestador_id).with_for_update())
        ).scalar_one_or_none()
        if prestador and prestador.is_ativo:
            prestador.is_ativo = False
            prestador_suspenso = True
            log_admin_action(db, admin, "prestador", prestador.id, "ADMIN_PRESTADOR_SUSPENSO", body.observacao,
                             {"is_ativo": True}, {"is_ativo": False}, {"denuncia_id": denuncia.id})
            notify(db, prestador.usuario_id, "Seu perfil de prestador foi suspenso", body.observacao,
                   "prestador", prestador.id)

    log_admin_action(db, admin, "denuncia", denuncia.id, "ADMIN_DENUNCIA_RESOLVIDA", body.observacao,
                     {"status": "PENDENTE"}, {"status": denuncia.status},
                     {"prestador_suspenso": prestador_suspenso})
    notify(
        db, denuncia.denunciante_id, "Sua denúncia foi analisada",
        "Obrigado: tomamos as medidas cabíveis." if body.decisao == ReportDecisionEnum.PROCEDENTE
        else "Após análise, não identificamos violação das regras.",
        "denuncia", denuncia.id,
    )
    await db.commit()
    return success_response({**_denuncia_dict(denuncia), "prestador_suspenso": prestador_suspenso})


# --- Avaliações ---

@router.get("/reviews")
async def list_reviews(
    nota_max: Optional[int] = Query(None, ge=1, le=5, description="Ex.: 2 para ver só avaliações negativas"),
    avaliado_id: Optional[str] = Query(None),
    avaliador_id: Optional[str] = Query(None),
    tipo_avaliacao: Optional[str] = Query(None),
    limit: int = Query(20, le=100),
    cursor: Optional[str] = Query(None),
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    query = select(Avaliacao)
    if nota_max is not None:
        query = query.where(Avaliacao.nota <= nota_max)
    if avaliado_id:
        query = query.where(Avaliacao.avaliado_id == avaliado_id)
    if avaliador_id:
        query = query.where(Avaliacao.avaliador_id == avaliador_id)
    if tipo_avaliacao:
        query = query.where(Avaliacao.tipo_avaliacao == tipo_avaliacao)
    page, meta = await paginate(db, query, Avaliacao.criado_em, limit, cursor)
    return success_response([_avaliacao_dict(a) for a in page], meta=meta)


@router.delete("/reviews/{review_id}")
async def delete_review(
    review_id: str,
    motivo: str = Query(..., min_length=3, max_length=1000),
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    avaliacao = (await db.execute(select(Avaliacao).where(Avaliacao.id == review_id))).scalar_one_or_none()
    if not avaliacao:
        return error_response("NOT_FOUND", "Avaliação não encontrada", status_code=404)

    snapshot = _avaliacao_dict(avaliacao)
    prestador = None
    if avaliacao.tipo_avaliacao == "CLIENTE_AVALIA_PRESTADOR":
        prestador = (
            await db.execute(
                select(Prestador)
                .join(OrdemServico, OrdemServico.prestador_id == Prestador.id)
                .where(OrdemServico.id == avaliacao.ordem_servico_id)
                .with_for_update(of=Prestador)
            )
        ).scalar_one_or_none()

    await db.delete(avaliacao)
    if prestador:
        await recalcular_avaliacao_prestador(db, prestador)

    log_admin_action(db, admin, "avaliacao", review_id, "ADMIN_AVALIACAO_REMOVIDA", motivo, snapshot, None)
    notify(db, snapshot["avaliador_id"], "Sua avaliação foi removida pela moderação", motivo, "avaliacao", review_id)
    await db.commit()
    return success_response(
        {
            "id": review_id,
            "message": "Avaliação removida",
            "prestador_avaliacao": money(prestador.avaliacao) if prestador else None,
        }
    )


# --- Serviços e portfólio ---

@router.patch("/services/{service_id}/status")
async def set_service_status(
    service_id: str,
    body: ServiceStatusRequest,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    servico = (await db.execute(select(Servico).where(Servico.id == service_id))).scalar_one_or_none()
    if not servico:
        return error_response("NOT_FOUND", "Serviço não encontrado", status_code=404)

    antes = servico.is_ativo
    servico.is_ativo = body.is_ativo
    log_admin_action(
        db, admin, "servico", servico.id,
        "ADMIN_SERVICO_REATIVADO" if body.is_ativo else "ADMIN_SERVICO_OCULTADO",
        body.motivo, {"is_ativo": antes}, {"is_ativo": servico.is_ativo},
    )
    prestador_usuario_id = (
        await db.execute(select(Prestador.usuario_id).where(Prestador.id == servico.prestador_id))
    ).scalar_one_or_none()
    notify(
        db, prestador_usuario_id,
        f"Seu serviço \"{servico.titulo}\" foi {'reativado' if body.is_ativo else 'ocultado'} pela moderação",
        body.motivo, "servico", servico.id,
    )
    await db.commit()
    return success_response({"id": servico.id, "titulo": servico.titulo, "is_ativo": servico.is_ativo})


@router.delete("/portfolio/{midia_id}")
async def delete_portfolio_media(
    midia_id: str,
    motivo: str = Query(..., min_length=3, max_length=1000),
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    midia = (await db.execute(select(PortfolioMidia).where(PortfolioMidia.id == midia_id))).scalar_one_or_none()
    if not midia:
        return error_response("NOT_FOUND", "Mídia não encontrada", status_code=404)

    snapshot = {"prestador_id": midia.prestador_id, "tipo": midia.tipo, "url": midia.url, "descricao": midia.descricao}
    prestador_usuario_id = (
        await db.execute(select(Prestador.usuario_id).where(Prestador.id == midia.prestador_id))
    ).scalar_one_or_none()

    await db.delete(midia)
    log_admin_action(db, admin, "portfolio_midia", midia_id, "ADMIN_PORTFOLIO_REMOVIDO", motivo, snapshot, None)
    notify(db, prestador_usuario_id, "Uma mídia do seu portfólio foi removida pela moderação", motivo,
           "portfolio_midia", midia_id)
    await db.commit()
    # Arquivo só sai do storage depois que o registro foi apagado com sucesso.
    await storage.delete_file("portfolio", snapshot["url"])
    return success_response({"id": midia_id, "message": "Mídia removida"})
