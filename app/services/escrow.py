"""Custódia (escrow) de uma OS: retém o pagamento e depois libera ao prestador, reembolsa o cliente ou divide.

Modelo de valores: o cliente paga serviço + taxa (CLIENT_FEE_PERCENT); o prestador recebe 100% do serviço.
A Transacao PAGAMENTO guarda valor_total (cobrado), valor_plataforma (taxa) e valor_prestador (serviço).

O chamador é responsável por travar a OS (SELECT ... FOR UPDATE), validar o status e dar commit.
"""
import logging
from dataclasses import dataclass, asdict
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.responses import AppError
from app.integrations.mercadopago.client import MercadoPagoError, mp_client, parse_order
from app.models.models import (
    Carteira,
    MovimentoCarteira,
    OrdemServico,
    Payment,
    PaymentStatus,
    Prestador,
    Transacao,
)
from app.services.notifications import notify

logger = logging.getLogger(__name__)

CENTS = Decimal("0.01")

DESTINO_CARTEIRA = "CARTEIRA"
DESTINO_GATEWAY = "GATEWAY"

GATEWAY_MERCADOPAGO = "MERCADOPAGO"
GATEWAY_SIMULACAO = "SIMULACAO"


def to_money(value) -> Decimal:
    return Decimal(str(value or 0)).quantize(CENTS, rounding=ROUND_HALF_UP)


def calcular_valores(valor_servico) -> tuple[Decimal, Decimal, Decimal]:
    """(serviço, taxa do cliente, total cobrado), arredondados ao centavo."""
    servico = to_money(valor_servico)
    taxa = to_money(servico * Decimal(str(settings.CLIENT_FEE_PERCENT)) / 100)
    return servico, taxa, servico + taxa


@dataclass
class HeldPayment:
    """Pagamento retido de uma OS e, quando houver, a cobrança no gateway que o originou."""
    transacao: Transacao
    payment: Optional[Payment] = None

    @property
    def valor_total(self) -> Decimal:
        return to_money(self.transacao.valor_total)

    @property
    def valor_prestador_retido(self) -> Decimal:
        return to_money(self.transacao.valor_prestador)


@dataclass
class Settlement:
    valor_total: float
    percentual_cliente: float
    valor_cliente: float
    valor_prestador: float
    valor_plataforma: float
    destino_reembolso: Optional[str]
    status_reembolso: Optional[str]  # REEMBOLSADO | PENDENTE (exige ação manual no gateway) | None

    def to_dict(self) -> dict:
        return asdict(self)


async def find_held_payment(db: AsyncSession, order: OrdemServico) -> Optional[HeldPayment]:
    tx_result = await db.execute(
        select(Transacao)
        .where(
            Transacao.ordem_servico_id == order.id,
            Transacao.tipo == "PAGAMENTO",
            Transacao.status == "RETIDO",
        )
        .order_by(Transacao.criado_em.desc())
        .with_for_update()
    )
    tx = tx_result.scalars().first()
    if tx is None:
        return None

    payment = None
    if tx.gateway == GATEWAY_MERCADOPAGO and tx.gateway_transaction_id:
        pay_result = await db.execute(
            select(Payment).where(Payment.mp_order_id == tx.gateway_transaction_id).with_for_update()
        )
        payment = pay_result.scalar_one_or_none()
    return HeldPayment(transacao=tx, payment=payment)


async def get_or_create_wallet(db: AsyncSession, usuario_id: str) -> Carteira:
    result = await db.execute(select(Carteira).where(Carteira.usuario_id == usuario_id).with_for_update())
    wallet = result.scalar_one_or_none()
    if wallet is None:
        wallet = Carteira(usuario_id=usuario_id, saldo=0, saldo_bloqueado=0)
        db.add(wallet)
        await db.flush()
    return wallet


def add_wallet_movement(db: AsyncSession, wallet: Carteira, tipo: str, valor: Decimal, descricao: str) -> Decimal:
    novo_saldo = to_money(wallet.saldo) + valor
    wallet.saldo = novo_saldo
    db.add(
        MovimentoCarteira(
            carteira_id=wallet.id,
            tipo=tipo,
            valor=valor,
            saldo_apos=novo_saldo,
            descricao=descricao,
        )
    )
    return novo_saldo


async def hold_payment(
    db: AsyncSession,
    order: OrdemServico,
    gateway: str,
    gateway_transaction_id: str,
    valor_total: Decimal,
    valor_plataforma: Decimal,
    valor_prestador: Decimal,
) -> Transacao:
    """Registra o pagamento retido e bloqueia a parte do prestador na carteira dele."""
    tx = Transacao(
        ordem_servico_id=order.id,
        tipo="PAGAMENTO",
        gateway=gateway,
        gateway_transaction_id=gateway_transaction_id,
        valor_total=valor_total,
        valor_plataforma=valor_plataforma,
        valor_prestador=valor_prestador,
        status="RETIDO",
    )
    db.add(tx)

    pres_result = await db.execute(select(Prestador).where(Prestador.id == order.prestador_id))
    prestador = pres_result.scalar_one_or_none()
    if prestador is not None:
        wallet = await get_or_create_wallet(db, prestador.usuario_id)
        wallet.saldo_bloqueado = to_money(wallet.saldo_bloqueado) + valor_prestador
    return tx


async def refund_gateway_payment(payment: Payment, valor: Decimal) -> tuple[str, str, Optional[str]]:
    """Estorna `valor` de uma cobrança no gateway. Retorna (gateway, status, id_externo).

    A chave de idempotência depende só do estado já gravado: se o commit local falhar depois do
    estorno, a nova tentativa reaproveita o mesmo estorno em vez de devolver o dinheiro duas vezes.
    """
    valor = to_money(valor)
    reembolsado = to_money(payment.valor_reembolsado)
    if valor <= 0 or reembolsado + valor > to_money(payment.amount):
        raise AppError(409, "REFUND_EXCEEDS_PAYMENT", "Valor do estorno maior que o saldo do pagamento")

    if (payment.mp_order_id or "").startswith("sim-"):
        gateway, refund_id = GATEWAY_SIMULACAO, f"sim-refund-{payment.id}-{reembolsado}"
    else:
        # Estorno total vai com corpo vazio; parcial informa o pagamento (PAY...) e o valor em texto.
        total = reembolsado == 0 and valor == to_money(payment.amount)
        key = f"refund:{payment.id}:{reembolsado}:{valor}"
        try:
            response = await run_in_threadpool(
                mp_client.refund_order, payment.mp_order_id, key,
                None if total else payment.mp_payment_id, None if total else str(valor),
            )
        except MercadoPagoError as e:
            raise AppError(502, "GATEWAY_REFUND_FAILED", f"Falha no estorno Mercado Pago: {e}")
        refund_ids = parse_order(response).refund_ids
        gateway, refund_id = GATEWAY_MERCADOPAGO, (refund_ids[-1] if refund_ids else None)

    payment.valor_reembolsado = reembolsado + valor
    if to_money(payment.valor_reembolsado) >= to_money(payment.amount):
        payment.status = PaymentStatus.REFUNDED
    return gateway, "REEMBOLSADO", refund_id or None


async def _refund_on_gateway(held: HeldPayment, valor: Decimal) -> tuple[str, str, Optional[str]]:
    tx = held.transacao
    if held.payment is not None:
        return await refund_gateway_payment(held.payment, valor)
    gateway_id = tx.gateway_transaction_id or ""
    if gateway_id.startswith("sim-"):
        return tx.gateway or GATEWAY_SIMULACAO, "REEMBOLSADO", f"sim-refund-{gateway_id[4:]}"
    # Pagamento legado sem cobrança rastreável: o estorno precisa ser feito à mão.
    return tx.gateway or "DESCONHECIDO", "PENDENTE", None


async def settle_order(
    db: AsyncSession,
    order: OrdemServico,
    held: HeldPayment,
    percentual_cliente: Decimal,
    destino_reembolso: str,
    descricao: str,
) -> Settlement:
    """Divide o valor retido: `percentual_cliente`% do total cobrado volta ao cliente (taxa incluída,
    proporcionalmente), o prestador recebe o restante do valor do serviço e a plataforma o restante da taxa.
    """
    percentual = Decimal(str(percentual_cliente))
    if percentual < 0 or percentual > 100:
        raise AppError(400, "INVALID_PERCENT", "Percentual deve estar entre 0 e 100", field="percentual_cliente")

    valor_total = held.valor_total
    valor_cliente = to_money(valor_total * percentual / 100)
    valor_prestador = to_money(held.valor_prestador_retido * (100 - percentual) / 100)
    valor_plataforma = valor_total - valor_cliente - valor_prestador  # absorve o arredondamento

    # Prestador: desbloqueia o que foi retido e credita a parte que lhe cabe.
    pres_result = await db.execute(select(Prestador).where(Prestador.id == order.prestador_id))
    prestador = pres_result.scalar_one_or_none()
    if prestador is not None:
        wallet = await get_or_create_wallet(db, prestador.usuario_id)
        wallet.saldo_bloqueado = max(Decimal("0"), to_money(wallet.saldo_bloqueado) - held.valor_prestador_retido)
        if valor_prestador > 0:
            add_wallet_movement(db, wallet, "LIBERACAO_ESCROW", valor_prestador, f"{descricao} - OS {order.codigo_os}")

    status_reembolso = None
    if valor_cliente > 0:
        if destino_reembolso == DESTINO_CARTEIRA:
            client_wallet = await get_or_create_wallet(db, order.cliente_id)
            add_wallet_movement(db, client_wallet, "REEMBOLSO", valor_cliente, f"{descricao} - OS {order.codigo_os}")
            gateway, status_reembolso, gateway_id = DESTINO_CARTEIRA, "REEMBOLSADO", None
        else:
            gateway, status_reembolso, gateway_id = await _refund_on_gateway(held, valor_cliente)

        db.add(
            Transacao(
                ordem_servico_id=order.id,
                tipo="REEMBOLSO",
                gateway=gateway,
                gateway_transaction_id=gateway_id,
                valor_total=valor_cliente,
                valor_plataforma=0,
                valor_prestador=0,
                status=status_reembolso,
            )
        )

    held.transacao.status = "REEMBOLSADO" if percentual == 100 else "LIBERADO"

    return Settlement(
        valor_total=float(valor_total),
        percentual_cliente=float(percentual),
        valor_cliente=float(valor_cliente),
        valor_prestador=float(valor_prestador),
        valor_plataforma=float(valor_plataforma),
        destino_reembolso=destino_reembolso if valor_cliente > 0 else None,
        status_reembolso=status_reembolso,
    )


async def release_to_provider(
    db: AsyncSession,
    order: OrdemServico,
    prestador_usuario_id: Optional[str],
    descricao: str,
    aprovado_pelo_cliente: bool,
) -> Optional[Settlement]:
    """Encerra a OS liberando 100% do valor do serviço ao prestador (aprovação do cliente ou prazo)."""
    held = await find_held_payment(db, order)
    settlement = None
    if held is not None:
        settlement = await settle_order(db, order, held, Decimal("0"), DESTINO_GATEWAY, descricao)
    order.status = "FINALIZADO"
    order.cliente_aprovou = aprovado_pelo_cliente
    if not order.data_fim:
        order.data_fim = datetime.utcnow()
    if prestador_usuario_id and settlement is not None:
        notify(
            db, prestador_usuario_id, "PAGAMENTO_LIBERADO", "Pagamento liberado",
            f"{descricao}: R$ {settlement.valor_prestador:.2f} da {order.codigo_os} liberados na sua carteira.",
            "ordem_prestador", order.id,
        )
    return settlement
