from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from typing import Optional
from datetime import datetime, timezone, timedelta
from app.core.database import get_db
from app.core.dependencies import get_current_admin
from app.models.models import (
    Usuario, OrdemServico, Transacao, Verificacao, Saque, Disputa, LogAtividade
)
from app.schemas.admin import ActivateUserRequest
from app.core.responses import success_response, error_response
from app.services import storage

router = APIRouter()


@router.get("/users")
async def list_users(
    is_ativo: Optional[bool] = Query(None),
    tipo_usuario: Optional[str] = Query(None),
    limit: int = Query(20, le=100),
    cursor: Optional[str] = Query(None),
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    query = select(Usuario)
    if is_ativo is not None:
        query = query.where(Usuario.is_ativo == is_ativo)
    if tipo_usuario:
        query = query.where(Usuario.tipo_usuario == tipo_usuario)
    if cursor:
        query = query.where(Usuario.criado_em < cursor)
    query = query.order_by(Usuario.criado_em.desc()).limit(limit + 1)

    result = await db.execute(query)
    items = result.scalars().all()
    has_more = len(items) > limit
    page = items[:limit]
    next_cursor = page[-1].criado_em.isoformat() if has_more and page else None

    def _user_dict(u: Usuario) -> dict:
        return {
            "id": u.id,
            "nome": u.nome,
            "email": u.email,
            "tipo_usuario": u.tipo_usuario,
            "is_ativo": u.is_ativo,
            "is_verificado": u.is_verificado,
            "is_admin": u.is_admin,
            "criado_em": u.criado_em.isoformat() if u.criado_em else None,
        }

    return success_response(
        [_user_dict(u) for u in page],
        meta={"has_more": has_more, "next_cursor": next_cursor},
    )


@router.patch("/users/{user_id}/activate")
async def activate_user(
    user_id: str,
    body: ActivateUserRequest,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Usuario).where(Usuario.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        return error_response("NOT_FOUND", "Usuário não encontrado", status_code=404)

    user.is_ativo = body.is_ativo
    await db.commit()
    return success_response(
        {
            "id": user.id,
            "is_ativo": user.is_ativo,
            "message": "Conta ativada" if body.is_ativo else "Conta desativada",
        }
    )


@router.get("/orders")
async def list_all_orders(
    status: Optional[str] = Query(None),
    limit: int = Query(20, le=100),
    cursor: Optional[str] = Query(None),
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    query = select(OrdemServico)
    if status:
        query = query.where(OrdemServico.status == status)
    if cursor:
        query = query.where(OrdemServico.criado_em < cursor)
    query = query.order_by(OrdemServico.criado_em.desc()).limit(limit + 1)

    result = await db.execute(query)
    items = result.scalars().all()
    has_more = len(items) > limit
    page = items[:limit]
    next_cursor = page[-1].criado_em.isoformat() if has_more and page else None

    def _order_dict(o: OrdemServico) -> dict:
        return {
            "id": o.id,
            "codigo_os": o.codigo_os,
            "status": o.status,
            "valor_final": float(o.valor_final) if o.valor_final else None,
            "cliente_id": o.cliente_id,
            "prestador_id": o.prestador_id,
            "criado_em": o.criado_em.isoformat() if o.criado_em else None,
        }

    return success_response(
        [_order_dict(o) for o in page],
        meta={"has_more": has_more, "next_cursor": next_cursor},
    )


@router.get("/transactions")
async def list_all_transactions(
    tipo: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    limit: int = Query(20, le=100),
    cursor: Optional[str] = Query(None),
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    query = select(Transacao)
    if tipo:
        query = query.where(Transacao.tipo == tipo)
    if status:
        query = query.where(Transacao.status == status)
    if cursor:
        query = query.where(Transacao.criado_em < cursor)
    query = query.order_by(Transacao.criado_em.desc()).limit(limit + 1)

    result = await db.execute(query)
    items = result.scalars().all()
    has_more = len(items) > limit
    page = items[:limit]
    next_cursor = page[-1].criado_em.isoformat() if has_more and page else None

    def _tx_dict(t: Transacao) -> dict:
        return {
            "id": t.id,
            "tipo": t.tipo,
            "gateway": t.gateway,
            "valor_total": float(t.valor_total) if t.valor_total else None,
            "status": t.status,
            "criado_em": t.criado_em.isoformat() if t.criado_em else None,
        }

    return success_response(
        [_tx_dict(t) for t in page],
        meta={"has_more": has_more, "next_cursor": next_cursor},
    )


@router.get("/kyc/pending")
async def list_pending_kyc(
    limit: int = Query(20, le=100),
    cursor: Optional[str] = Query(None),
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    query = select(Verificacao).where(Verificacao.status == "PENDENTE")
    if cursor:
        query = query.where(Verificacao.criado_em < cursor)
    query = query.order_by(Verificacao.criado_em.asc()).limit(limit + 1)

    result = await db.execute(query)
    items = result.scalars().all()
    has_more = len(items) > limit
    page = items[:limit]
    next_cursor = page[-1].criado_em.isoformat() if has_more and page else None

    async def _kyc_dict(v: Verificacao) -> dict:
        documento_url = None if storage.is_legacy_mock_url(v.documento_url) else (
            await storage.create_signed_url(v.documento_url) if v.documento_url else None
        )
        selfie_url = None if storage.is_legacy_mock_url(v.selfie_url) else (
            await storage.create_signed_url(v.selfie_url) if v.selfie_url else None
        )
        return {
            "id": v.id,
            "usuario_id": v.usuario_id,
            "status": v.status,
            "documento_url": documento_url,
            "selfie_url": selfie_url,
            "reenvio_necessario": storage.is_legacy_mock_url(v.documento_url) or storage.is_legacy_mock_url(v.selfie_url),
            "criado_em": v.criado_em.isoformat() if v.criado_em else None,
        }

    if page:
        db.add(LogAtividade(
            usuario_id=admin.id,
            entidade="verificacao",
            acao="KYC_LISTA_VISUALIZADA",
            dados={"ids": [v.id for v in page]},
        ))
        await db.commit()

    return success_response(
        [await _kyc_dict(v) for v in page],
        meta={"has_more": has_more, "next_cursor": next_cursor},
    )


@router.get("/withdrawals/pending")
async def list_pending_withdrawals(
    limit: int = Query(20, le=100),
    cursor: Optional[str] = Query(None),
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    query = select(Saque).where(Saque.status.in_(["SOLICITADO", "EM_PROCESSAMENTO"]))
    if cursor:
        query = query.where(Saque.solicitado_em < cursor)
    query = query.order_by(Saque.solicitado_em.asc()).limit(limit + 1)

    result = await db.execute(query)
    items = result.scalars().all()
    has_more = len(items) > limit
    page = items[:limit]
    next_cursor = page[-1].solicitado_em.isoformat() if has_more and page else None

    def _saque_dict(s: Saque) -> dict:
        return {
            "id": s.id,
            "usuario_id": s.usuario_id,
            "valor": float(s.valor) if s.valor else None,
            "status": s.status,
            "conta_bancaria_id": s.conta_bancaria_id,
            "solicitado_em": s.solicitado_em.isoformat() if s.solicitado_em else None,
        }

    return success_response(
        [_saque_dict(s) for s in page],
        meta={"has_more": has_more, "next_cursor": next_cursor},
    )


@router.get("/disputes")
async def list_all_disputes(
    status: Optional[str] = Query(None),
    limit: int = Query(20, le=100),
    cursor: Optional[str] = Query(None),
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    query = select(Disputa)
    if status:
        query = query.where(Disputa.status == status)
    if cursor:
        query = query.where(Disputa.criado_em < cursor)
    query = query.order_by(Disputa.criado_em.desc()).limit(limit + 1)

    result = await db.execute(query)
    items = result.scalars().all()
    has_more = len(items) > limit
    page = items[:limit]
    next_cursor = page[-1].criado_em.isoformat() if has_more and page else None

    def _disputa_dict(d: Disputa) -> dict:
        return {
            "id": d.id,
            "ordem_servico_id": d.ordem_servico_id,
            "aberto_por": d.aberto_por,
            "motivo": d.motivo,
            "status": d.status,
            "criado_em": d.criado_em.isoformat() if d.criado_em else None,
        }

    return success_response(
        [_disputa_dict(d) for d in page],
        meta={"has_more": has_more, "next_cursor": next_cursor},
    )


@router.get("/metrics")
async def get_metrics(
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    now = datetime.utcnow()
    mes_passado = now - timedelta(days=30)

    # Active users
    users_result = await db.execute(
        select(func.count()).select_from(Usuario).where(Usuario.is_ativo == True)
    )
    usuarios_ativos = users_result.scalar() or 0

    # Orders last 30 days
    orders_result = await db.execute(
        select(func.count()).select_from(OrdemServico).where(OrdemServico.criado_em >= mes_passado)
    )
    os_ultimo_mes = orders_result.scalar() or 0

    # Volume last 30 days
    volume_result = await db.execute(
        select(func.sum(Transacao.valor_total)).where(
            Transacao.criado_em >= mes_passado,
            Transacao.status.in_(["RETIDO", "LIBERADO"]),
        )
    )
    volume_financeiro_mes = float(volume_result.scalar() or 0)

    # Completion rate
    total_os_result = await db.execute(select(func.count()).select_from(OrdemServico))
    total_os = total_os_result.scalar() or 1

    finalizadas_result = await db.execute(
        select(func.count()).select_from(OrdemServico).where(OrdemServico.status == "FINALIZADO")
    )
    finalizadas = finalizadas_result.scalar() or 0
    taxa_conclusao = round((finalizadas / total_os) * 100, 2)

    # Open disputes
    disputas_result = await db.execute(
        select(func.count()).select_from(Disputa).where(Disputa.status.in_(["ABERTA", "EM_ANALISE"]))
    )
    disputas_abertas = disputas_result.scalar() or 0

    # Pending KYC
    kyc_result = await db.execute(
        select(func.count()).select_from(Verificacao).where(Verificacao.status == "PENDENTE")
    )
    kyc_pendentes = kyc_result.scalar() or 0

    return success_response(
        {
            "usuarios_ativos": usuarios_ativos,
            "os_ultimo_mes": os_ultimo_mes,
            "volume_financeiro_mes": volume_financeiro_mes,
            "taxa_conclusao": taxa_conclusao,
            "disputas_abertas": disputas_abertas,
            "kyc_pendentes": kyc_pendentes,
        }
    )
