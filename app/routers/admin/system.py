from datetime import datetime, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, insert, literal, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_admin
from app.core.responses import error_response, success_response
from app.models.models import (
    Denuncia,
    Disputa,
    LogAtividade,
    Notificacao,
    OrdemServico,
    RevisaoFoto,
    Saque,
    Transacao,
    Usuario,
    Verificacao,
    gen_uuid,
)
from app.schemas.admin import AdminNotificationRequest
from app.services.admin import iso, log_admin_action, paginate

router = APIRouter()


@router.post("/notifications", status_code=201)
async def send_notification(
    body: AdminNotificationRequest,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    if body.broadcast:
        # INSERT ... SELECT: um aviso para cada usuário ativo, sem carregar todos em memória.
        result = await db.execute(
            insert(Notificacao).from_select(
                ["id", "usuario_id", "titulo", "corpo", "tipo", "lida", "enviada_push", "criado_em"],
                select(
                    func.gen_random_uuid(),
                    Usuario.id,
                    literal(body.titulo),
                    literal(body.corpo),
                    literal("AVISO_ADMIN"),
                    literal(False),
                    literal(False),
                    func.now(),
                ).where(Usuario.is_ativo == True),
            )
        )
        total = result.rowcount
    else:
        ids = list(dict.fromkeys(body.usuario_ids))
        existentes = (await db.execute(select(Usuario.id).where(Usuario.id.in_(ids)))).scalars().all()
        faltando = sorted(set(ids) - set(existentes))
        if faltando:
            return error_response("NOT_FOUND", f"Usuários não encontrados: {', '.join(faltando[:10])}",
                                  field="usuario_ids", status_code=404)
        for usuario_id in existentes:
            db.add(Notificacao(id=gen_uuid(), usuario_id=usuario_id, titulo=body.titulo, corpo=body.corpo,
                               tipo="AVISO_ADMIN"))
        total = len(existentes)

    log_admin_action(db, admin, "notificacao", None, "ADMIN_NOTIFICACAO_ENVIADA", None,
                     extra={"titulo": body.titulo, "broadcast": body.broadcast, "destinatarios": total})
    await db.commit()
    return success_response({"enviadas": total, "broadcast": body.broadcast}, status_code=201)


@router.get("/audit-logs")
async def list_audit_logs(
    usuario_id: Optional[str] = Query(None, description="Quem executou a ação"),
    entidade: Optional[str] = Query(None),
    entidade_id: Optional[str] = Query(None),
    acao: Optional[str] = Query(None),
    limit: int = Query(50, le=200),
    cursor: Optional[str] = Query(None),
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    query = select(LogAtividade)
    if usuario_id:
        query = query.where(LogAtividade.usuario_id == usuario_id)
    if entidade:
        query = query.where(LogAtividade.entidade == entidade)
    if entidade_id:
        query = query.where(LogAtividade.entidade_id == entidade_id)
    if acao:
        query = query.where(LogAtividade.acao == acao)
    page, meta = await paginate(db, query, LogAtividade.criado_em, limit, cursor)
    return success_response(
        [
            {
                "id": log.id,
                "usuario_id": log.usuario_id,
                "entidade": log.entidade,
                "entidade_id": log.entidade_id,
                "acao": log.acao,
                "dados": log.dados,
                "criado_em": iso(log.criado_em),
            }
            for log in page
        ],
        meta=meta,
    )


@router.get("/metrics")
async def get_metrics(
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    async def _count(query) -> int:
        return (await db.execute(query)).scalar() or 0

    mes_passado = datetime.utcnow() - timedelta(days=30)

    usuarios_ativos = await _count(select(func.count()).select_from(Usuario).where(Usuario.is_ativo == True))
    os_ultimo_mes = await _count(
        select(func.count()).select_from(OrdemServico).where(OrdemServico.criado_em >= mes_passado)
    )
    volume_financeiro_mes = float(
        (
            await db.execute(
                select(func.sum(Transacao.valor_total)).where(
                    Transacao.criado_em >= mes_passado,
                    Transacao.tipo == "PAGAMENTO",
                    Transacao.status.in_(["RETIDO", "LIBERADO"]),
                )
            )
        ).scalar()
        or 0
    )
    total_os = await _count(select(func.count()).select_from(OrdemServico)) or 1
    finalizadas = await _count(
        select(func.count()).select_from(OrdemServico).where(OrdemServico.status == "FINALIZADO")
    )

    return success_response(
        {
            "usuarios_ativos": usuarios_ativos,
            "os_ultimo_mes": os_ultimo_mes,
            "volume_financeiro_mes": volume_financeiro_mes,
            "taxa_conclusao": round((finalizadas / total_os) * 100, 2),
            "disputas_abertas": await _count(
                select(func.count()).select_from(Disputa).where(Disputa.status.in_(["ABERTA", "EM_ANALISE"]))
            ),
            "kyc_pendentes": await _count(
                select(func.count()).select_from(Verificacao).where(Verificacao.status == "PENDENTE")
            ),
            "saques_pendentes": await _count(
                select(func.count()).select_from(Saque).where(Saque.status.in_(["SOLICITADO", "EM_PROCESSAMENTO"]))
            ),
            "denuncias_pendentes": await _count(
                select(func.count()).select_from(Denuncia).where(Denuncia.status == "PENDENTE")
            ),
            "fotos_pendentes": await _count(
                select(func.count()).select_from(RevisaoFoto).where(RevisaoFoto.status == "PENDENTE")
            ),
            "reembolsos_pendentes_manual": await _count(
                select(func.count()).select_from(Transacao).where(
                    Transacao.tipo == "REEMBOLSO", Transacao.status == "PENDENTE"
                )
            ),
        }
    )
