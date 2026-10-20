"""Liquidação do escrow de uma OS: libera ao prestador, reembolsa o cliente ou divide entre os dois.

Usado pelas rotas de admin (liberar, reembolsar, cancelar) e pela resolução de disputas.
O chamador é responsável por travar a OS (SELECT ... FOR UPDATE), validar o status e dar commit.
"""
from dataclasses import dataclass, asdict
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

import stripe
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.responses import AppError
from app.integrations.mercadopago.client import mp_client
from app.models.models import (
    Carteira,
    MovimentoCarteira,
    OrdemServico,
    Payment,
    PaymentStatus,
    Prestador,
    Transacao,
)

CENTS = Decimal("0.01")

DESTINO_CARTEIRA = "CARTEIRA"
DESTINO_GATEWAY = "GATEWAY"


def to_money(value) -> Decimal:
    return Decimal(str(value or 0)).quantize(CENTS, rounding=ROUND_HALF_UP)


@dataclass
class HeldPayment:
    """Pagamento retido de uma OS: Transacao (Stripe/simulação) ou Payment (MercadoPago)."""
    valor_total: Decimal
    transacao: Optional[Transacao] = None
    payment: Optional[Payment] = None

    @property
    def held_in_wallet(self) -> bool:
        # Só o fluxo de Transacao bloqueia o valor na carteira do prestador ao pagar.
        return self.transacao is not None

    @property
    def valor_prestador_retido(self) -> Decimal:
        if self.transacao is not None and self.transacao.valor_prestador is not None:
            return to_money(self.transacao.valor_prestador)
        return to_money(self.valor_total * (1 - Decimal(str(settings.PLATFORM_FEE_PERCENT)) / 100))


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
    if tx is not None:
        return HeldPayment(valor_total=to_money(tx.valor_total), transacao=tx)

    pay_result = await db.execute(
        select(Payment)
        .where(Payment.order_id == order.id, Payment.status == PaymentStatus.APPROVED)
        .order_by(Payment.created_at.desc())
        .with_for_update()
    )
    payment = pay_result.scalars().first()
    if payment is not None:
        return HeldPayment(valor_total=to_money(payment.amount), payment=payment)
    return None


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


async def _refund_on_gateway(held: HeldPayment, valor: Decimal, total: bool) -> tuple[str, str, Optional[str]]:
    """Executa o reembolso no gateway de origem. Retorna (gateway, status, id_externo)."""
    tx = held.transacao
    if tx is not None:
        gateway_id = tx.gateway_transaction_id or ""
        if gateway_id.startswith("sim-"):
            return tx.gateway or "SIMULACAO", "REEMBOLSADO", f"sim-refund-{gateway_id[4:]}"
        if tx.gateway == "STRIPE" and gateway_id.startswith("pi_") and settings.STRIPE_SECRET_KEY:
            stripe.api_key = settings.STRIPE_SECRET_KEY
            try:
                refund = await run_in_threadpool(
                    stripe.Refund.create,
                    payment_intent=gateway_id,
                    amount=int(valor * 100),
                )
            except stripe.StripeError as e:
                raise AppError(502, "GATEWAY_REFUND_FAILED", f"Falha no reembolso Stripe: {e}")
            return "STRIPE", "REEMBOLSADO", refund.id
        return tx.gateway or "DESCONHECIDO", "PENDENTE", None

    payment = held.payment
    if payment is not None and payment.mp_order_id and settings.MERCADOPAGO_ACCESS_TOKEN:
        try:
            refund_object = None
            if not total:
                mp_order = await run_in_threadpool(mp_client.get_order, payment.mp_order_id)
                payments = (mp_order.get("transactions") or {}).get("payments") or []
                if not payments:
                    raise ValueError("pedido sem transação de pagamento")
                refund_object = {"transactions": [{"id": payments[0]["id"], "amount": str(valor)}]}
            response = await run_in_threadpool(mp_client.refund_order, payment.mp_order_id, refund_object)
        except (ValueError, KeyError) as e:
            raise AppError(502, "GATEWAY_REFUND_FAILED", f"Falha no reembolso Mercado Pago: {e}")
        if total:
            payment.status = PaymentStatus.REFUNDED
        return "MERCADOPAGO", "REEMBOLSADO", str(response.get("id") or payment.mp_order_id)
    return "MERCADOPAGO", "PENDENTE", None


async def settle_order(
    db: AsyncSession,
    order: OrdemServico,
    held: HeldPayment,
    percentual_cliente: Decimal,
    destino_reembolso: str,
    descricao: str,
) -> Settlement:
    """Divide o valor retido: `percentual_cliente`% volta ao cliente, o restante (menos a taxa) vai ao prestador."""
    percentual = Decimal(str(percentual_cliente))
    if percentual < 0 or percentual > 100:
        raise AppError(400, "INVALID_PERCENT", "Percentual deve estar entre 0 e 100", field="percentual_cliente")

    fee = Decimal(str(settings.PLATFORM_FEE_PERCENT)) / 100
    valor_total = held.valor_total
    valor_cliente = to_money(valor_total * percentual / 100)
    restante = valor_total - valor_cliente
    valor_plataforma = to_money(restante * fee)
    valor_prestador = restante - valor_plataforma

    # Prestador: desbloqueia o que foi retido e credita a parte que lhe cabe.
    pres_result = await db.execute(select(Prestador).where(Prestador.id == order.prestador_id))
    prestador = pres_result.scalar_one_or_none()
    if prestador is not None:
        wallet = await get_or_create_wallet(db, prestador.usuario_id)
        if held.held_in_wallet:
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
            gateway, status_reembolso, gateway_id = await _refund_on_gateway(held, valor_cliente, total=percentual == 100)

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

    if held.transacao is not None:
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
