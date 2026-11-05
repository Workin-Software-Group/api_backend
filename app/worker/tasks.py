import asyncio
import logging
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import settings
from app.core.datas import horario_br
from app.core.responses import AppError
from app.integrations.mercadopago.client import MercadoPagoError
from app.models.models import Disputa, OrdemServico, Payment, PaymentStatus
from app.services import alerts, escrow
from app.services import payment as payment_service
from app.services.notifications import notify, prestador_usuario_id
from app.worker.celery_app import celery_app
from app.worker.db import WorkerSession

logger = logging.getLogger(__name__)

# Folga depois do vencimento antes de encerrar a cobrança (o Pix pode ter sido pago no último segundo).
EXPIRATION_GRACE = timedelta(minutes=2)
BATCH_SIZE = 200


@celery_app.task(bind=True, max_retries=10)
def process_mercadopago_order(self, mp_order_id: str):
    async def run():
        async with WorkerSession() as db:
            status = await payment_service.process_gateway_notification(db, mp_order_id)
            await db.commit()
            return status

    try:
        return asyncio.run(run())
    except MercadoPagoError as e:
        if not e.retryable:
            logger.warning("Notificação da order %s descartada: %s", mp_order_id, e)
            return None
        raise self.retry(exc=e, countdown=min(600, 15 * 2 ** self.request.retries))
    except SQLAlchemyError as e:
        # Inclui conflito de índice único com outro processo aplicando o mesmo estado: refazer é seguro.
        raise self.retry(exc=e, countdown=min(600, 15 * 2 ** self.request.retries))


async def _reconcile_one(payment_id: str, now: datetime) -> None:
    async with WorkerSession() as db:
        payment = (await db.execute(select(Payment).where(Payment.id == payment_id))).scalar_one_or_none()
        if payment is None:
            return
        order = await payment_service.lock_order(db, payment.order_id)
        payment = await payment_service.lock_payment(db, payment_id)
        if payment.status == PaymentStatus.PENDING:
            if payment.expira_em and payment.expira_em + EXPIRATION_GRACE < now:
                await payment_service.close_pending(db, order, payment)
            else:
                await payment_service.refresh_from_gateway(db, order, payment)
        elif payment.status == PaymentStatus.APPROVED and not payment.capturado:
            await payment_service.refund_uncaptured(db, order, payment)
        await db.commit()


async def _reconcile() -> int:
    now = datetime.utcnow()
    async with WorkerSession() as db:
        pending = await db.scalars(
            select(Payment.id)
            .where(Payment.status == PaymentStatus.PENDING, Payment.created_at < now - timedelta(minutes=1))
            .order_by(Payment.created_at)
            .limit(BATCH_SIZE)
        )
        uncaptured = await db.scalars(
            select(Payment.id)
            .where(Payment.status == PaymentStatus.APPROVED, Payment.capturado.is_(False))
            .limit(BATCH_SIZE)
        )
        ids = list(pending) + list(uncaptured)

    for payment_id in ids:
        try:
            await _reconcile_one(payment_id, now)
        except (AppError, MercadoPagoError, SQLAlchemyError):
            logger.exception("Reconciliação da cobrança %s falhou; tenta de novo no próximo ciclo", payment_id)
    return len(ids)


@celery_app.task
def reconcile_payments():
    """Rede de segurança do webhook: confirma Pix pagos, encerra vencidos e estorna duplicados."""
    return asyncio.run(_reconcile())


async def _release_one(order_id: str, limite: datetime) -> None:
    async with WorkerSession() as db:
        order = await payment_service.lock_order(db, order_id)
        if order is None or order.status != "CONCLUIDO" or not order.data_fim or order.data_fim > limite:
            return
        disputa_aberta = await db.scalar(
            select(Disputa.id).where(
                Disputa.ordem_servico_id == order.id, Disputa.status.in_(["ABERTA", "EM_ANALISE"])
            )
        )
        if disputa_aberta:
            return
        usuario_prestador = await prestador_usuario_id(db, order.prestador_id)
        await escrow.release_to_provider(
            db, order, usuario_prestador,
            f"Liberação automática após {settings.AUTO_RELEASE_DAYS} dias", aprovado_pelo_cliente=False,
        )
        notify(
            db, order.cliente_id, "PAGAMENTO_LIBERADO", "Pagamento liberado",
            f"O prazo para conferir a {order.codigo_os} terminou e o pagamento foi liberado ao prestador.",
            "ordem_cliente", order.id,
        )
        await db.commit()
        logger.info("OS %s liberada automaticamente", order.id)


async def _auto_release() -> int:
    limite = datetime.utcnow() - timedelta(days=settings.AUTO_RELEASE_DAYS)
    async with WorkerSession() as db:
        ids = list(
            await db.scalars(
                select(OrdemServico.id)
                .where(OrdemServico.status == "CONCLUIDO", OrdemServico.data_fim <= limite)
                .limit(BATCH_SIZE)
            )
        )
    for order_id in ids:
        try:
            await _release_one(order_id, limite)
        except (AppError, MercadoPagoError, SQLAlchemyError):
            logger.exception("Liberação automática da OS %s falhou; tenta de novo no próximo ciclo", order_id)
    return len(ids)


@celery_app.task
def auto_release_orders():
    """Libera ao prestador as OS concluídas há mais de AUTO_RELEASE_DAYS sem aprovação nem disputa."""
    return asyncio.run(_auto_release())


async def _expire_one(order_id: str, agora: datetime) -> None:
    async with WorkerSession() as db:
        order = await payment_service.lock_order(db, order_id)
        if (
            order is None or order.status != "AGUARDANDO_PAGAMENTO"
            or not order.data_agendada or order.data_agendada > agora
        ):
            return
        # Se o Pix for pago depois disto, a captura vê a OS cancelada e estorna sozinha.
        order.status = "CANCELADO"
        await payment_service.cancel_pending_for_order(db, order)
        quando = horario_br(order.data_agendada)
        notify(
            db, order.cliente_id, "OS_CANCELADA", "Ordem de serviço cancelada",
            f"A {order.codigo_os} foi cancelada porque o pagamento não foi feito até {quando}.",
            "ordem_cliente", order.id,
        )
        notify(
            db, await prestador_usuario_id(db, order.prestador_id), "OS_CANCELADA",
            "Ordem de serviço cancelada",
            f"O cliente não pagou a {order.codigo_os} até {quando} e ela foi cancelada. Não é preciso ir ao local.",
            "ordem_prestador", order.id,
        )
        await db.commit()
        logger.info("OS %s cancelada por falta de pagamento", order.id)


async def _remind_one(order_id: str, agora: datetime, limite: datetime) -> None:
    async with WorkerSession() as db:
        order = await payment_service.lock_order(db, order_id)
        if (
            order is None or order.status != "AGUARDANDO_PAGAMENTO" or order.lembrete_pagamento_em
            or not order.data_agendada or not agora < order.data_agendada <= limite
        ):
            return
        order.lembrete_pagamento_em = agora
        notify(
            db, order.cliente_id, "OS_AGENDADA", "Pague para garantir o agendamento",
            f"A {order.codigo_os} está marcada para {horario_br(order.data_agendada)}. "
            "Se o pagamento não for feito até lá, ela será cancelada.",
            "ordem_cliente", order.id,
        )
        await db.commit()


async def _remind_and_expire() -> int:
    agora = datetime.utcnow()
    limite = agora + timedelta(hours=settings.PAYMENT_REMINDER_HOURS)
    async with WorkerSession() as db:
        vencidas = list(await db.scalars(
            select(OrdemServico.id)
            .where(OrdemServico.status == "AGUARDANDO_PAGAMENTO", OrdemServico.data_agendada <= agora)
            .limit(BATCH_SIZE)
        ))
        lembrar = list(await db.scalars(
            select(OrdemServico.id)
            .where(
                OrdemServico.status == "AGUARDANDO_PAGAMENTO",
                OrdemServico.data_agendada > agora,
                OrdemServico.data_agendada <= limite,
                OrdemServico.lembrete_pagamento_em.is_(None),
            )
            .limit(BATCH_SIZE)
        ))
    for order_id in vencidas:
        try:
            await _expire_one(order_id, agora)
        except (AppError, MercadoPagoError, SQLAlchemyError):
            logger.exception("Cancelamento por falta de pagamento da OS %s falhou; tenta no próximo ciclo", order_id)
    for order_id in lembrar:
        try:
            await _remind_one(order_id, agora, limite)
        except SQLAlchemyError:
            logger.exception("Lembrete de pagamento da OS %s falhou; tenta no próximo ciclo", order_id)
    return len(vencidas) + len(lembrar)


@celery_app.task
def remind_and_expire_unpaid_orders():
    """Lembra o cliente de pagar antes da data agendada e cancela a OS se a data chegar sem pagamento."""
    return asyncio.run(_remind_and_expire())


@celery_app.task
def worker_heartbeat():
    """Prova de vida: só roda se o beat agendou e o worker executou. A vigia fica na API."""
    alerts.record_heartbeat()


async def _alert_payment_problems() -> int:
    async with WorkerSession() as db:
        return await alerts.report_payment_problems(db, datetime.utcnow())


@celery_app.task
def alert_payment_problems():
    """Avisa por e-mail sobre divergências, estornos por fora e reembolsos que precisam de uma pessoa."""
    return asyncio.run(_alert_payment_problems())


async def _alert_pending_withdrawals() -> int:
    async with WorkerSession() as db:
        return await alerts.report_pending_withdrawals(db)


@celery_app.task
def alert_pending_withdrawals():
    """Avisa por e-mail dos saques novos, que dependem da transferência manual da equipe."""
    return asyncio.run(_alert_pending_withdrawals())
