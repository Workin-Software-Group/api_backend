"""Cobrança Pix via Mercado Pago com custódia própria.

Garantias de idempotência:
- uma cobrança pendente e uma capturada por OS (índices parciais em `payments`);
- chave de idempotência e id local determinísticos por OS + tentativa: repetir a criação
  depois de uma falha devolve a mesma cobrança no gateway;
- o estado vem sempre da API do Mercado Pago (nunca do corpo do webhook) e só avança
  (PENDING -> REJECTED/CANCELLED -> APPROVED -> REFUNDED/CHARGED_BACK);
- a captura acontece com a OS travada; um segundo pagamento aprovado para a mesma OS
  não é capturado e é estornado.

Ordem de travas para evitar deadlock: sempre a OS primeiro, depois a cobrança.
"""
import logging
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional

from dateutil import parser as date_parser
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.responses import AppError
from app.integrations.mercadopago.client import MercadoPagoError, mp_client
from app.models.models import LogAtividade, OrdemServico, Payment, PaymentStatus, Transacao, Usuario
from app.services import escrow
from app.services.notifications import notify
from app.services.order_lifecycle import confirm_order_payment

logger = logging.getLogger(__name__)

# Namespace fixo para derivar o id local da cobrança a partir da chave de idempotência.
_PAYMENT_NAMESPACE = uuid.UUID("6f1d2c4e-8a3b-4f5e-9c7d-1b2a3c4d5e6f")

# Cobrança pendente com menos tempo que isso até vencer não é reaproveitada.
REUSE_MIN_REMAINING = timedelta(minutes=2)

_STATUS_MP = {
    "pending": PaymentStatus.PENDING,
    "in_process": PaymentStatus.PENDING,
    "authorized": PaymentStatus.PENDING,
    "approved": PaymentStatus.APPROVED,
    "in_mediation": PaymentStatus.APPROVED,
    "rejected": PaymentStatus.REJECTED,
    "cancelled": PaymentStatus.CANCELLED,
    "refunded": PaymentStatus.REFUNDED,
    "charged_back": PaymentStatus.CHARGED_BACK,
}

_RANK = {
    PaymentStatus.PENDING: 0,
    PaymentStatus.REJECTED: 1,
    PaymentStatus.CANCELLED: 1,
    PaymentStatus.APPROVED: 2,
    PaymentStatus.REFUNDED: 3,
    PaymentStatus.CHARGED_BACK: 3,
}


def map_mp_status(mp_status: Optional[str]) -> PaymentStatus:
    return _STATUS_MP.get((mp_status or "").lower(), PaymentStatus.PENDING)


def can_transition(atual: PaymentStatus, novo: PaymentStatus) -> bool:
    return _RANK[novo] > _RANK[atual]


def _utcnow() -> datetime:
    return datetime.utcnow()


def _parse_mp_datetime(value: Optional[str]) -> Optional[datetime]:
    """Datas do Mercado Pago vêm com fuso (-04:00); gravamos em UTC sem fuso, como o resto do banco."""
    if not value:
        return None
    try:
        parsed = date_parser.isoparse(value)
    except (ValueError, TypeError):
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def is_simulated(payment: Payment) -> bool:
    return (payment.mp_payment_id or "").startswith("sim-")


def payment_to_dict(payment: Payment, order: Optional[OrdemServico] = None) -> dict:
    data = {
        "id": payment.id,
        "ordem_servico_id": payment.order_id,
        "metodo": payment.metodo,
        "status": payment.status.value if payment.status else None,
        "valor_servico": float(payment.valor_servico) if payment.valor_servico is not None else None,
        "taxa_cliente": float(payment.taxa_cliente) if payment.taxa_cliente is not None else None,
        "taxa_cliente_percentual": settings.CLIENT_FEE_PERCENT,
        "valor_total": float(payment.amount) if payment.amount is not None else None,
        "valor_reembolsado": float(payment.valor_reembolsado or 0),
        "qr_code": payment.qr_code if payment.status == PaymentStatus.PENDING else None,
        "qr_code_base64": payment.qr_code_base64 if payment.status == PaymentStatus.PENDING else None,
        "ticket_url": payment.ticket_url if payment.status == PaymentStatus.PENDING else None,
        "expira_em": payment.expira_em.isoformat() + "Z" if payment.expira_em else None,
        "aprovado_em": payment.aprovado_em.isoformat() + "Z" if payment.aprovado_em else None,
        "simulado": is_simulated(payment),
    }
    if order is not None:
        data["ordem_servico_status"] = order.status
    return data


# populate_existing: se o objeto já estava na sessão, recarrega os campos depois de obter a trava,
# em vez de devolver o estado lido antes (que outro processo pode ter mudado).
async def lock_order(db: AsyncSession, order_id: str) -> Optional[OrdemServico]:
    result = await db.execute(
        select(OrdemServico).where(OrdemServico.id == order_id)
        .with_for_update().execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


async def lock_payment(db: AsyncSession, payment_id: str) -> Optional[Payment]:
    result = await db.execute(
        select(Payment).where(Payment.id == payment_id)
        .with_for_update().execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


def _log(db: AsyncSession, payment: Payment, acao: str, dados: dict) -> None:
    db.add(LogAtividade(entidade="payment", entidade_id=payment.id, acao=acao, dados=dados))


# --- Gateway (Mercado Pago ou simulação) ---

def _simulated_mp(payment: Payment, status: str) -> dict:
    return {
        "id": payment.mp_payment_id,
        "status": status,
        "status_detail": "simulado",
        "external_reference": payment.id,
        "currency_id": "BRL",
        "transaction_amount": float(payment.amount),
        "transaction_amount_refunded": float(payment.valor_reembolsado or 0),
        "date_approved": datetime.now(timezone.utc).isoformat() if status == "approved" else None,
        "date_of_expiration": (payment.expira_em.replace(tzinfo=timezone.utc).isoformat() if payment.expira_em else None),
        "point_of_interaction": {"transaction_data": {
            "qr_code": f"00020126SIMULADO-WORKIN-{payment.id}",
            "qr_code_base64": None,
            "ticket_url": None,
        }},
        "fee_details": [],
    }


def _mp_payload(order: OrdemServico, payment: Payment, cliente: Usuario, expira: datetime) -> dict:
    nome = (cliente.nome or "").strip().split()
    payer = {"email": cliente.email}
    if nome:
        payer["first_name"] = nome[0]
        if len(nome) > 1:
            payer["last_name"] = " ".join(nome[1:])
    if cliente.cpf:
        payer["identification"] = {"type": "CPF", "number": cliente.cpf}

    body = {
        "transaction_amount": float(payment.amount),
        "description": f"Workin - {order.codigo_os}",
        "payment_method_id": "pix",
        "external_reference": payment.id,
        "date_of_expiration": expira.replace(tzinfo=timezone.utc).isoformat(timespec="milliseconds"),
        "payer": payer,
        "metadata": {"ordem_servico_id": order.id, "tentativa": payment.tentativa},
    }
    notification_url = settings.mercadopago_notification_url
    if notification_url.startswith("https://"):  # o gateway recusa URL sem HTTPS
        body["notification_url"] = notification_url
    return body


async def _gateway_get(payment: Payment) -> dict:
    if is_simulated(payment):
        return _simulated_mp(payment, (payment.mp_status or "pending"))
    return await run_in_threadpool(mp_client.get_payment, payment.mp_payment_id)


async def _gateway_cancel(payment: Payment) -> dict:
    if is_simulated(payment):
        return _simulated_mp(payment, "cancelled")
    try:
        return await run_in_threadpool(mp_client.cancel_payment, payment.mp_payment_id)
    except MercadoPagoError as e:
        if e.retryable:
            raise
        # 4xx: em geral já foi pago ou encerrado; o estado atual decide.
        return await run_in_threadpool(mp_client.get_payment, payment.mp_payment_id)


def _fill_from_gateway(payment: Payment, mp: dict) -> None:
    payment.mp_payment_id = str(mp["id"])
    tx_data = (mp.get("point_of_interaction") or {}).get("transaction_data") or {}
    payment.qr_code = tx_data.get("qr_code") or payment.qr_code
    payment.qr_code_base64 = tx_data.get("qr_code_base64") or payment.qr_code_base64
    payment.ticket_url = tx_data.get("ticket_url") or payment.ticket_url
    payment.expira_em = _parse_mp_datetime(mp.get("date_of_expiration")) or payment.expira_em
    payment.mp_status = mp.get("status")
    payment.mp_status_detail = mp.get("status_detail")


def _divergence(payment: Payment, mp: dict) -> Optional[str]:
    if str(mp.get("id")) != str(payment.mp_payment_id):
        return "id"
    ref = mp.get("external_reference")
    if ref and ref != payment.id:
        return "external_reference"
    if (mp.get("currency_id") or "BRL") != "BRL":
        return "moeda"
    if escrow.to_money(mp.get("transaction_amount")) != escrow.to_money(payment.amount):
        return "valor"
    return None


# --- Criação ---

async def create_or_reuse_pix(db: AsyncSession, order: OrdemServico, cliente: Usuario) -> Payment:
    """Devolve a cobrança Pix em aberto da OS ou cria uma nova tentativa.

    O chamador trava a OS (`lock_order`), valida dono/status e dá commit.
    """
    now = _utcnow()
    pending = (
        await db.execute(
            select(Payment)
            .where(Payment.order_id == order.id, Payment.status == PaymentStatus.PENDING)
            .with_for_update()
        )
    ).scalar_one_or_none()

    if pending is not None:
        if pending.expira_em and pending.expira_em - now > REUSE_MIN_REMAINING:
            return pending
        # Vencida ou perto de vencer: encerra no gateway antes de abrir outra, para não haver dois QR válidos.
        await close_pending(db, order, pending)
        if order.status != "AGUARDANDO_PAGAMENTO" or pending.status == PaymentStatus.APPROVED:
            return pending
        if pending.status == PaymentStatus.PENDING:
            raise AppError(503, "PAYMENT_GATEWAY_BUSY", "Não foi possível renovar o Pix agora. Tente novamente.")

    valor_servico, taxa, total = escrow.calcular_valores(order.valor_final)
    if valor_servico <= 0:
        raise AppError(400, "INVALID_AMOUNT", "Ordem de serviço sem valor definido")

    ultima = await db.scalar(select(func.max(Payment.tentativa)).where(Payment.order_id == order.id))
    tentativa = (ultima or 0) + 1
    key = f"pix:{order.id}:{tentativa}"
    payment = Payment(
        id=str(uuid.uuid5(_PAYMENT_NAMESPACE, key)),
        order_id=order.id,
        idempotency_key=key,
        tentativa=tentativa,
        metodo="PIX",
        status=PaymentStatus.PENDING,
        valor_servico=valor_servico,
        taxa_cliente=taxa,
        amount=total,
        valor_reembolsado=Decimal("0"),
        capturado=False,
    )
    expira = now + timedelta(minutes=settings.PIX_EXPIRATION_MINUTES)
    payment.expira_em = expira

    if settings.PAYMENT_SIMULATION_ENABLED:
        payment.mp_payment_id = f"sim-{payment.id}"
        mp = _simulated_mp(payment, "pending")
    else:
        try:
            mp = await run_in_threadpool(
                mp_client.create_payment, _mp_payload(order, payment, cliente, expira), key
            )
        except MercadoPagoError as e:
            raise AppError(502, "PAYMENT_GATEWAY_ERROR", "Não foi possível gerar o Pix agora. Tente novamente.") from e
        payment.mp_payment_id = str(mp.get("id"))

    divergencia = _divergence(payment, mp)
    if divergencia:
        logger.error("Pix criado com divergência (%s) para a cobrança %s", divergencia, payment.id)
        raise AppError(502, "PAYMENT_GATEWAY_MISMATCH", "Resposta inesperada do gateway de pagamento")

    _fill_from_gateway(payment, mp)
    db.add(payment)
    await db.flush()
    logger.info("Pix criado: cobranca=%s os=%s tentativa=%s", payment.id, order.id, tentativa)

    # Já veio aprovado (improvável em Pix, mas possível ao reaproveitar a chave de idempotência).
    if map_mp_status(mp.get("status")) != PaymentStatus.PENDING:
        await apply_gateway_state(db, order, payment, mp)
    return payment


# --- Aplicação do estado do gateway ---

async def apply_gateway_state(db: AsyncSession, order: OrdemServico, payment: Payment, mp: dict) -> bool:
    """Aplica o estado do Mercado Pago à cobrança (OS e cobrança já travadas). Retorna se mudou o status."""
    divergencia = _divergence(payment, mp)
    if divergencia:
        logger.error("Divergência (%s) entre gateway e cobrança %s: estado ignorado", divergencia, payment.id)
        _log(db, payment, "PAGAMENTO_DIVERGENTE", {"campo": divergencia, "mp_status": mp.get("status")})
        return False

    _fill_from_gateway(payment, mp)
    fees = mp.get("fee_details") or []
    if fees:
        payment.tarifa_gateway = sum((escrow.to_money(f.get("amount")) for f in fees), Decimal("0"))
    reembolsado_mp = escrow.to_money(mp.get("transaction_amount_refunded"))
    if reembolsado_mp > escrow.to_money(payment.valor_reembolsado):
        payment.valor_reembolsado = min(reembolsado_mp, escrow.to_money(payment.amount))

    atual = payment.status
    novo = map_mp_status(mp.get("status"))
    if not can_transition(atual, novo):
        return False

    payment.status = novo
    logger.info("Cobrança %s: %s -> %s", payment.id, atual.value, novo.value)

    if novo == PaymentStatus.APPROVED:
        payment.aprovado_em = _parse_mp_datetime(mp.get("date_approved")) or _utcnow()
        await _capture(db, order, payment)
    elif novo in (PaymentStatus.REFUNDED, PaymentStatus.CHARGED_BACK) and payment.capturado:
        held = await db.execute(
            select(Transacao).where(
                Transacao.ordem_servico_id == order.id,
                Transacao.tipo == "PAGAMENTO",
                Transacao.status == "RETIDO",
                Transacao.gateway_transaction_id == payment.mp_payment_id,
            )
        )
        if held.scalars().first() is not None:
            # Estorno ou contestação feito fora da plataforma com o valor ainda em custódia: exige ação do admin.
            logger.error("Cobrança %s %s fora da plataforma com valor retido na OS %s", payment.id, novo.value, order.id)
            _log(db, payment, "PAGAMENTO_ESTORNADO_EXTERNAMENTE", {"status": novo.value, "ordem_servico_id": order.id})
    return True


async def _capture(db: AsyncSession, order: OrdemServico, payment: Payment) -> None:
    ja_capturado = await db.scalar(
        select(func.count()).select_from(Payment).where(Payment.order_id == order.id, Payment.capturado.is_(True))
    )
    if order.status != "AGUARDANDO_PAGAMENTO" or ja_capturado:
        # Pagamento duplicado ou de OS já cancelada: não entra na custódia e volta ao cliente.
        logger.warning("Cobrança %s aprovada para OS %s em %s: será estornada", payment.id, order.id, order.status)
        _log(db, payment, "PAGAMENTO_DUPLICADO", {"ordem_servico_status": order.status})
        try:
            await refund_uncaptured(db, order, payment)
        except AppError:
            logger.exception("Estorno da cobrança %s falhou; a reconciliação tenta de novo", payment.id)
        return

    payment.capturado = True
    await escrow.hold_payment(
        db,
        order,
        escrow.GATEWAY_SIMULACAO if is_simulated(payment) else escrow.GATEWAY_MERCADOPAGO,
        payment.mp_payment_id,
        valor_total=escrow.to_money(payment.amount),
        valor_plataforma=escrow.to_money(payment.taxa_cliente),
        valor_prestador=escrow.to_money(payment.valor_servico),
    )
    await confirm_order_payment(db, order)
    notify(
        db, order.cliente_id, "PAGAMENTO_RECEBIDO", "Pagamento confirmado",
        f"Recebemos o seu Pix da {order.codigo_os}. O agendamento está confirmado e o valor fica "
        "protegido até você aprovar o serviço.",
        "ordem_cliente", order.id,
    )


async def refund_uncaptured(db: AsyncSession, order: OrdemServico, payment: Payment) -> None:
    """Estorna integralmente uma cobrança aprovada que não quitou a OS (duplicada ou OS cancelada)."""
    if payment.status != PaymentStatus.APPROVED or payment.capturado:
        return
    restante = escrow.to_money(payment.amount) - escrow.to_money(payment.valor_reembolsado)
    if restante <= 0:
        return
    gateway, status, refund_id = await escrow.refund_gateway_payment(payment, restante)
    db.add(
        Transacao(
            ordem_servico_id=order.id,
            tipo="REEMBOLSO",
            gateway=gateway,
            gateway_transaction_id=refund_id,
            valor_total=restante,
            valor_plataforma=0,
            valor_prestador=0,
            status=status,
        )
    )
    notify(
        db, order.cliente_id, "AVISO_ADMIN", "Pix estornado",
        f"Recebemos um Pix a mais para a {order.codigo_os}. R$ {restante:.2f} foram devolvidos à sua conta.",
        "ordem_cliente", order.id,
    )


# --- Operações usadas por rotas e jobs ---

async def close_pending(db: AsyncSession, order: OrdemServico, payment: Payment) -> None:
    """Cancela a cobrança no gateway e aplica o estado final (que pode ser 'aprovado', se pagou no limite)."""
    if payment.status != PaymentStatus.PENDING:
        return
    try:
        mp = await _gateway_cancel(payment)
    except MercadoPagoError:
        logger.warning("Não foi possível encerrar a cobrança %s agora", payment.id)
        return
    await apply_gateway_state(db, order, payment, mp)


async def cancel_pending_for_order(db: AsyncSession, order: OrdemServico) -> None:
    """Encerra Pix em aberto de uma OS que está sendo cancelada (OS já travada)."""
    result = await db.execute(
        select(Payment)
        .where(Payment.order_id == order.id, Payment.status == PaymentStatus.PENDING)
        .with_for_update()
    )
    for payment in result.scalars().all():
        await close_pending(db, order, payment)


async def refresh_from_gateway(db: AsyncSession, order: OrdemServico, payment: Payment) -> bool:
    """Reconsulta a cobrança no gateway (OS e cobrança travadas). Falhas de rede não mudam nada."""
    if not payment.mp_payment_id:
        return False
    try:
        mp = await _gateway_get(payment)
    except MercadoPagoError:
        logger.warning("Consulta da cobrança %s ao gateway falhou", payment.id)
        return False
    return await apply_gateway_state(db, order, payment, mp)


async def process_gateway_notification(db: AsyncSession, mp_payment_id: str) -> Optional[str]:
    """Processa uma notificação: consulta o gateway (fonte da verdade) e aplica. Retorna o status final."""
    payment = (
        await db.execute(select(Payment).where(Payment.mp_payment_id == str(mp_payment_id)))
    ).scalar_one_or_none()
    mp = None
    if payment is None:
        # A notificação pode chegar antes do commit da criação; procura pela referência externa.
        mp = await run_in_threadpool(mp_client.get_payment, str(mp_payment_id))
        ref = mp.get("external_reference")
        if ref:
            payment = (await db.execute(select(Payment).where(Payment.id == ref))).scalar_one_or_none()
        if payment is None:
            logger.warning("Notificação de pagamento %s sem cobrança local", mp_payment_id)
            return None

    order = await lock_order(db, payment.order_id)
    payment = await lock_payment(db, payment.id)
    if mp is None:
        mp = await _gateway_get(payment)
    if payment.mp_payment_id is None:
        payment.mp_payment_id = str(mp.get("id"))
    await apply_gateway_state(db, order, payment, mp)
    return payment.status.value


async def simulate_approval(db: AsyncSession, order: OrdemServico, payment: Payment) -> None:
    if not settings.PAYMENT_SIMULATION_ENABLED or not is_simulated(payment):
        raise AppError(403, "SIMULATION_DISABLED", "Simulação de pagamento desabilitada")
    await apply_gateway_state(db, order, payment, _simulated_mp(payment, "approved"))
