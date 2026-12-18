from datetime import datetime
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.datas import para_utc
from app.core.database import get_db
from app.core.dependencies import get_current_admin
from app.core.responses import error_response, success_response
from app.models.models import (
    Avaliacao,
    Chat,
    Disputa,
    LogAtividade,
    Mensagem,
    OrdemServico,
    Payment,
    Prestador,
    Proposta,
    Solicitacao,
    Transacao,
    Usuario,
)
from app.schemas.admin import (
    AdminOrderCancel,
    AdminOrderRefund,
    AdminOrderSchedule,
    AdminOrderStatusUpdate,
    AdminReasonRequest,
)
from app.services import escrow
from app.services import payment as payment_service
from app.services.admin import iso, log_admin_action, money, notify, paginate
from app.services.order_lifecycle import confirm_order_payment
from app.services.schedule import check_order_schedule

router = APIRouter()

TERMINAIS = ("FINALIZADO", "CANCELADO")
PAGOS = ("PAGAMENTO_CONFIRMADO", "AGENDADO", "EM_ANDAMENTO", "CONCLUIDO")


def _order_dict(o: OrdemServico) -> dict:
    return {
        "id": o.id,
        "codigo_os": o.codigo_os,
        "status": o.status,
        "valor_final": money(o.valor_final),
        "cliente_id": o.cliente_id,
        "prestador_id": o.prestador_id,
        "proposta_id": o.proposta_id,
        "data_agendada": iso(o.data_agendada),
        "data_inicio": iso(o.data_inicio),
        "data_fim": iso(o.data_fim),
        "cliente_aprovou": o.cliente_aprovou,
        "criado_em": iso(o.criado_em),
    }


def _tx_dict(t: Transacao) -> dict:
    return {
        "id": t.id,
        "tipo": t.tipo,
        "gateway": t.gateway,
        "gateway_transaction_id": t.gateway_transaction_id,
        "valor_total": money(t.valor_total),
        "valor_plataforma": money(t.valor_plataforma),
        "valor_prestador": money(t.valor_prestador),
        "status": t.status,
        "criado_em": iso(t.criado_em),
    }


async def _lock_order(db: AsyncSession, order_id: str) -> Optional[OrdemServico]:
    result = await db.execute(select(OrdemServico).where(OrdemServico.id == order_id).with_for_update())
    return result.scalar_one_or_none()


async def _prestador_usuario_id(db: AsyncSession, prestador_id: str) -> Optional[str]:
    result = await db.execute(select(Prestador.usuario_id).where(Prestador.id == prestador_id))
    return result.scalar_one_or_none()


async def _notify_parties(db: AsyncSession, order: OrdemServico, titulo: str, corpo: str) -> None:
    notify(db, order.cliente_id, titulo, corpo, "ordem_servico", order.id)
    notify(db, await _prestador_usuario_id(db, order.prestador_id), titulo, corpo, "ordem_servico", order.id)


async def _open_dispute(db: AsyncSession, order: OrdemServico) -> Optional[Disputa]:
    result = await db.execute(
        select(Disputa).where(Disputa.ordem_servico_id == order.id, Disputa.status.in_(["ABERTA", "EM_ANALISE"]))
    )
    return result.scalars().first()


@router.get("/orders")
async def list_all_orders(
    status: Optional[str] = Query(None, description="Um ou mais status separados por vírgula"),
    cliente_id: Optional[str] = Query(None),
    prestador_id: Optional[str] = Query(None),
    codigo_os: Optional[str] = Query(None),
    limit: int = Query(20, le=100),
    cursor: Optional[str] = Query(None),
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    query = select(OrdemServico)
    if status:
        statuses = [s.strip() for s in status.split(",") if s.strip()]
        query = query.where(OrdemServico.status.in_(statuses))
    if cliente_id:
        query = query.where(OrdemServico.cliente_id == cliente_id)
    if prestador_id:
        query = query.where(OrdemServico.prestador_id == prestador_id)
    if codigo_os:
        query = query.where(OrdemServico.codigo_os == codigo_os)
    page, meta = await paginate(db, query, OrdemServico.criado_em, limit, cursor)
    return success_response([_order_dict(o) for o in page], meta=meta)


@router.get("/orders/{order_id}")
async def get_order_detail(
    order_id: str,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    order = (await db.execute(select(OrdemServico).where(OrdemServico.id == order_id))).scalar_one_or_none()
    if not order:
        return error_response("NOT_FOUND", "Ordem de serviço não encontrada", status_code=404)

    proposta = (await db.execute(select(Proposta).where(Proposta.id == order.proposta_id))).scalar_one_or_none()
    solicitacao = None
    if proposta:
        solicitacao = (
            await db.execute(select(Solicitacao).where(Solicitacao.id == proposta.solicitacao_id))
        ).scalar_one_or_none()
    cliente = (await db.execute(select(Usuario).where(Usuario.id == order.cliente_id))).scalar_one_or_none()
    prestador = (await db.execute(select(Prestador).where(Prestador.id == order.prestador_id))).scalar_one_or_none()
    prestador_usuario = None
    if prestador:
        prestador_usuario = (
            await db.execute(select(Usuario).where(Usuario.id == prestador.usuario_id))
        ).scalar_one_or_none()

    transacoes = (
        await db.execute(select(Transacao).where(Transacao.ordem_servico_id == order.id).order_by(Transacao.criado_em))
    ).scalars().all()
    payments = (
        await db.execute(select(Payment).where(Payment.order_id == order.id).order_by(Payment.created_at))
    ).scalars().all()
    disputas = (
        await db.execute(select(Disputa).where(Disputa.ordem_servico_id == order.id).order_by(Disputa.criado_em))
    ).scalars().all()
    avaliacoes = (
        await db.execute(select(Avaliacao).where(Avaliacao.ordem_servico_id == order.id))
    ).scalars().all()
    chat = (await db.execute(select(Chat).where(Chat.ordem_servico_id == order.id))).scalar_one_or_none()
    total_mensagens = 0
    if chat:
        total_mensagens = (
            await db.execute(select(func.count()).select_from(Mensagem).where(Mensagem.chat_id == chat.id))
        ).scalar() or 0
    timeline = (
        await db.execute(
            select(LogAtividade)
            .where(LogAtividade.entidade == "ordem_servico", LogAtividade.entidade_id == order.id)
            .order_by(LogAtividade.criado_em)
        )
    ).scalars().all()

    def _pessoa(u: Optional[Usuario]) -> Optional[dict]:
        if not u:
            return None
        return {"id": u.id, "nome": u.nome, "email": u.email, "telefone": u.telefone, "is_ativo": u.is_ativo}

    data = _order_dict(order)
    data.update(
        {
            "cliente": _pessoa(cliente),
            "prestador": {**(_pessoa(prestador_usuario) or {}), "prestador_id": prestador.id} if prestador else None,
            "solicitacao": {
                "id": solicitacao.id,
                "titulo": solicitacao.titulo,
                "descricao": solicitacao.descricao,
                "status": solicitacao.status,
            }
            if solicitacao
            else None,
            "proposta": {
                "id": proposta.id,
                "valor": money(proposta.valor),
                "prazo_dias": proposta.prazo_dias,
                "rodada_negociacao": proposta.rodada_negociacao,
            }
            if proposta
            else None,
            "transacoes": [_tx_dict(t) for t in transacoes],
            "pagamentos_mercadopago": [
                {
                    "id": p.id,
                    "mp_order_id": p.mp_order_id,
                    "status": p.status.value if p.status else None,
                    "amount": money(p.amount),
                    "created_at": iso(p.created_at),
                }
                for p in payments
            ],
            "disputas": [
                {
                    "id": d.id,
                    "status": d.status,
                    "motivo": d.motivo,
                    "resolucao": d.resolucao,
                    "responsavel_id": d.responsavel_id,
                    "criado_em": iso(d.criado_em),
                }
                for d in disputas
            ],
            "avaliacoes": [
                {"id": a.id, "tipo_avaliacao": a.tipo_avaliacao, "nota": a.nota, "comentario": a.comentario}
                for a in avaliacoes
            ],
            "chat": {"id": chat.id, "total_mensagens": total_mensagens} if chat else None,
            "historico_admin": [
                {"acao": log.acao, "admin_id": log.usuario_id, "dados": log.dados, "criado_em": iso(log.criado_em)}
                for log in timeline
            ],
        }
    )
    return success_response(data)


@router.patch("/orders/{order_id}/status")
async def force_order_status(
    order_id: str,
    body: AdminOrderStatusUpdate,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    order = await _lock_order(db, order_id)
    if not order:
        return error_response("NOT_FOUND", "Ordem de serviço não encontrada", status_code=404)
    if order.status in TERMINAIS:
        return error_response("INVALID_STATUS", "Ordem já encerrada não pode mudar de status", status_code=400)
    if order.status == "EM_DISPUTA":
        return error_response("DISPUTE_OPEN", "Ordem em disputa: resolva pela rota de disputas", status_code=409)

    novo = body.status.value
    if novo == order.status:
        return error_response("NO_CHANGES", "A ordem já está neste status", status_code=400)

    antes = order.status
    if novo in ("PAGAMENTO_CONFIRMADO", "AGENDADO") and antes == "AGUARDANDO_PAGAMENTO":
        # Garante o chat da OS, como no fluxo normal de confirmação de pagamento.
        await confirm_order_payment(db, order)
    order.status = novo
    if novo == "EM_ANDAMENTO" and not order.data_inicio:
        order.data_inicio = datetime.utcnow()
    if novo == "CONCLUIDO" and not order.data_fim:
        order.data_fim = datetime.utcnow()

    log_admin_action(db, admin, "ordem_servico", order.id, "ADMIN_OS_STATUS_ALTERADO", body.motivo,
                     {"status": antes}, {"status": novo})
    await _notify_parties(db, order, f"OS {order.codigo_os}: status alterado pela administração", body.motivo)
    await db.commit()
    return success_response(_order_dict(order))


@router.patch("/orders/{order_id}/schedule")
async def reschedule_order(
    order_id: str,
    body: AdminOrderSchedule,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    order = await _lock_order(db, order_id)
    if not order:
        return error_response("NOT_FOUND", "Ordem de serviço não encontrada", status_code=404)
    if order.status not in ("AGUARDANDO_AGENDAMENTO", "AGUARDANDO_PAGAMENTO", "PAGAMENTO_CONFIRMADO", "AGENDADO"):
        return error_response("INVALID_STATUS", "Ordem não pode ser reagendada neste status", status_code=400)

    antes = {"status": order.status, "data_agendada": order.data_agendada}
    data_agendada = para_utc(body.data_agendada)
    await check_order_schedule(db, order, data_agendada)
    order.data_agendada = data_agendada
    order.lembrete_pagamento_em = None
    # Só fica AGENDADO depois de pago; sem pagamento, a data aguarda o Pix do cliente.
    order.status = "AGENDADO" if order.status in ("PAGAMENTO_CONFIRMADO", "AGENDADO") else "AGUARDANDO_PAGAMENTO"

    log_admin_action(db, admin, "ordem_servico", order.id, "ADMIN_OS_REAGENDADA", body.motivo,
                     antes, {"status": order.status, "data_agendada": order.data_agendada})
    await _notify_parties(db, order, f"OS {order.codigo_os} reagendada pela administração", body.motivo)
    await db.commit()
    return success_response(_order_dict(order))


async def _settle(db, admin, order, percentual, destino, motivo, status_final, acao, titulo):
    held = await escrow.find_held_payment(db, order)
    if held is None:
        return None, error_response("NO_HELD_PAYMENT", "Não há pagamento retido para esta OS", status_code=409)

    antes = order.status
    settlement = await escrow.settle_order(db, order, held, Decimal(str(percentual)), destino, titulo)
    order.status = status_final
    if status_final == "FINALIZADO" and not order.data_fim:
        order.data_fim = datetime.utcnow()

    log_admin_action(db, admin, "ordem_servico", order.id, acao, motivo,
                     {"status": antes}, {"status": status_final}, {"financeiro": settlement.to_dict()})
    await _notify_parties(db, order, f"OS {order.codigo_os}: {titulo.lower()}", motivo)
    await db.commit()
    return settlement, None


@router.post("/orders/{order_id}/release")
async def release_escrow(
    order_id: str,
    body: AdminReasonRequest,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    order = await _lock_order(db, order_id)
    if not order:
        return error_response("NOT_FOUND", "Ordem de serviço não encontrada", status_code=404)
    if order.status == "EM_DISPUTA":
        return error_response("DISPUTE_OPEN", "Ordem em disputa: resolva pela rota de disputas", status_code=409)
    if order.status not in PAGOS:
        return error_response("INVALID_STATUS", "Ordem não tem valor retido para liberar neste status", status_code=400)

    settlement, error = await _settle(
        db, admin, order, 0, escrow.DESTINO_GATEWAY, body.motivo,
        "FINALIZADO", "ADMIN_ESCROW_LIBERADO", "Pagamento liberado ao prestador",
    )
    if error:
        return error
    return success_response({**_order_dict(order), "financeiro": settlement.to_dict()})


@router.post("/orders/{order_id}/refund")
async def refund_order(
    order_id: str,
    body: AdminOrderRefund,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    order = await _lock_order(db, order_id)
    if not order:
        return error_response("NOT_FOUND", "Ordem de serviço não encontrada", status_code=404)
    if order.status == "EM_DISPUTA":
        return error_response("DISPUTE_OPEN", "Ordem em disputa: resolva pela rota de disputas", status_code=409)
    if order.status not in PAGOS:
        return error_response("INVALID_STATUS", "Ordem não tem valor retido para reembolsar neste status", status_code=400)

    total = body.percentual_reembolso == 100
    settlement, error = await _settle(
        db, admin, order, body.percentual_reembolso, body.destino_reembolso.value, body.motivo,
        "CANCELADO" if total else "FINALIZADO", "ADMIN_OS_REEMBOLSADA",
        "Reembolso total ao cliente" if total else "Reembolso parcial ao cliente",
    )
    if error:
        return error
    return success_response({**_order_dict(order), "financeiro": settlement.to_dict()})


@router.post("/orders/{order_id}/cancel")
async def cancel_order(
    order_id: str,
    body: AdminOrderCancel,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    order = await _lock_order(db, order_id)
    if not order:
        return error_response("NOT_FOUND", "Ordem de serviço não encontrada", status_code=404)
    if order.status in TERMINAIS:
        return error_response("INVALID_STATUS", "Ordem já encerrada", status_code=400)
    if order.status == "EM_DISPUTA" or await _open_dispute(db, order):
        return error_response("DISPUTE_OPEN", "Ordem em disputa: resolva pela rota de disputas", status_code=409)

    if order.status in ("AGUARDANDO_AGENDAMENTO", "AGUARDANDO_PAGAMENTO"):
        # Nada foi pago: encerra a OS e o Pix em aberto (se pago mesmo assim, é estornado na captura).
        antes = order.status
        order.status = "CANCELADO"
        await payment_service.cancel_pending_for_order(db, order)
        log_admin_action(db, admin, "ordem_servico", order.id, "ADMIN_OS_CANCELADA", body.motivo,
                         {"status": antes}, {"status": "CANCELADO"})
        await _notify_parties(db, order, f"OS {order.codigo_os} cancelada pela administração", body.motivo)
        await db.commit()
        return success_response({**_order_dict(order), "financeiro": None})

    settlement, error = await _settle(
        db, admin, order, body.percentual_reembolso, body.destino_reembolso.value, body.motivo,
        "CANCELADO", "ADMIN_OS_CANCELADA", "OS cancelada pela administração",
    )
    if error:
        return error
    return success_response({**_order_dict(order), "financeiro": settlement.to_dict()})
