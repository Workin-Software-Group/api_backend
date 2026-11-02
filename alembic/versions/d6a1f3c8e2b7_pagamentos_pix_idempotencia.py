"""pagamentos Pix: campos da cobrança, eventos de webhook e travas de idempotência no banco

- payments: id do pagamento no Mercado Pago, chave de idempotência, tentativa, valores
  (serviço + taxa do cliente = total), dados do QR Code, expiração e marca de captura.
- Índices parciais: no máximo uma cobrança pendente e uma capturada por OS.
- transacoes: no máximo um pagamento retido/liberado por OS e um registro por id do gateway.
- carteiras: uma por usuário e saldos nunca negativos.
- webhook_events: deduplicação das notificações recebidas.

Revision ID: d6a1f3c8e2b7
Revises: c5d8e2f4a6b1
Create Date: 2026-11-02 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'd6a1f3c8e2b7'
down_revision: Union[str, None] = 'c5d8e2f4a6b1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Postgres 12+ aceita ADD VALUE em transação; o valor só não pode ser usado nesta mesma migration.
    op.execute("ALTER TYPE paymentstatus ADD VALUE IF NOT EXISTS 'CHARGED_BACK'")

    op.add_column("payments", sa.Column("mp_payment_id", sa.String(40), nullable=True))
    op.add_column("payments", sa.Column("idempotency_key", sa.String(100), nullable=True))
    op.add_column("payments", sa.Column("tentativa", sa.Integer(), nullable=False, server_default="1"))
    op.add_column("payments", sa.Column("metodo", sa.String(20), nullable=False, server_default="PIX"))
    op.add_column("payments", sa.Column("mp_status", sa.String(30), nullable=True))
    op.add_column("payments", sa.Column("mp_status_detail", sa.String(60), nullable=True))
    op.add_column("payments", sa.Column("valor_servico", sa.Numeric(10, 2), nullable=True))
    op.add_column("payments", sa.Column("taxa_cliente", sa.Numeric(10, 2), nullable=True))
    op.add_column("payments", sa.Column("tarifa_gateway", sa.Numeric(10, 2), nullable=True))
    op.add_column("payments", sa.Column("valor_reembolsado", sa.Numeric(10, 2), nullable=False, server_default="0"))
    op.add_column("payments", sa.Column("capturado", sa.Boolean(), nullable=False, server_default="false"))
    op.add_column("payments", sa.Column("qr_code", sa.Text(), nullable=True))
    op.add_column("payments", sa.Column("qr_code_base64", sa.Text(), nullable=True))
    op.add_column("payments", sa.Column("ticket_url", sa.Text(), nullable=True))
    op.add_column("payments", sa.Column("expira_em", sa.DateTime(), nullable=True))
    op.add_column("payments", sa.Column("aprovado_em", sa.DateTime(), nullable=True))

    # Cobranças pendentes do fluxo antigo (Orders API) não têm id de pagamento e não podem ser
    # acompanhadas pelo fluxo novo; encerra antes de criar o índice de uma pendente por OS.
    op.execute("UPDATE payments SET status = 'CANCELLED' WHERE status = 'PENDING' AND mp_payment_id IS NULL")

    op.create_unique_constraint("uq_payments_mp_payment_id", "payments", ["mp_payment_id"])
    op.create_unique_constraint("uq_payments_idempotency_key", "payments", ["idempotency_key"])
    op.create_check_constraint("ck_payments_amount_positivo", "payments", "amount > 0")
    op.create_check_constraint(
        "ck_payments_reembolso_valido", "payments", "valor_reembolsado >= 0 AND valor_reembolsado <= amount"
    )
    op.create_index(
        "uq_payments_os_pendente", "payments", ["order_id"], unique=True,
        postgresql_where=sa.text("status = 'PENDING'"),
    )
    op.create_index(
        "uq_payments_os_capturado", "payments", ["order_id"], unique=True,
        postgresql_where=sa.text("capturado"),
    )
    op.create_index("ix_payments_status_created", "payments", ["status", "created_at"])

    op.create_index(
        "uq_transacoes_gateway_id", "transacoes", ["gateway", "gateway_transaction_id", "tipo"], unique=True,
        postgresql_where=sa.text("gateway_transaction_id IS NOT NULL"),
    )
    op.create_index(
        "uq_transacoes_os_pagamento_ativo", "transacoes", ["ordem_servico_id"], unique=True,
        postgresql_where=sa.text("tipo = 'PAGAMENTO' AND status IN ('RETIDO', 'LIBERADO')"),
    )

    # NULLs não conflitam no UNIQUE, então carteiras órfãs antigas (usuario_id nulo) não bloqueiam.
    op.create_unique_constraint("uq_carteiras_usuario", "carteiras", ["usuario_id"])
    op.create_check_constraint("ck_carteiras_saldo_nao_negativo", "carteiras", "saldo >= 0")
    op.create_check_constraint("ck_carteiras_bloqueado_nao_negativo", "carteiras", "saldo_bloqueado >= 0")

    op.create_table(
        "webhook_events",
        sa.Column("id", postgresql.UUID(as_uuid=False), primary_key=True),
        sa.Column("provedor", sa.String(30), nullable=False),
        sa.Column("request_id", sa.String(120), nullable=False),
        sa.Column("topico", sa.String(50), nullable=True),
        sa.Column("recurso_id", sa.String(120), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=True),
        sa.Column("recebido_em", sa.DateTime(), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("provedor", "request_id", name="uq_webhook_events_provedor_request"),
    )
    op.create_index("ix_webhook_events_recurso", "webhook_events", ["provedor", "recurso_id"])
    # Mesma política da migration c5d8e2f4a6b1: nada acessível pela API pública do Supabase.
    op.execute("ALTER TABLE public.webhook_events ENABLE ROW LEVEL SECURITY")
    op.execute("REVOKE ALL ON public.webhook_events FROM anon, authenticated")


def downgrade() -> None:
    op.drop_index("ix_webhook_events_recurso", table_name="webhook_events")
    op.drop_table("webhook_events")

    op.drop_constraint("ck_carteiras_bloqueado_nao_negativo", "carteiras", type_="check")
    op.drop_constraint("ck_carteiras_saldo_nao_negativo", "carteiras", type_="check")
    op.drop_constraint("uq_carteiras_usuario", "carteiras", type_="unique")

    op.drop_index("uq_transacoes_os_pagamento_ativo", table_name="transacoes")
    op.drop_index("uq_transacoes_gateway_id", table_name="transacoes")

    op.drop_index("ix_payments_status_created", table_name="payments")
    op.drop_index("uq_payments_os_capturado", table_name="payments")
    op.drop_index("uq_payments_os_pendente", table_name="payments")
    op.drop_constraint("ck_payments_reembolso_valido", "payments", type_="check")
    op.drop_constraint("ck_payments_amount_positivo", "payments", type_="check")
    op.drop_constraint("uq_payments_idempotency_key", "payments", type_="unique")
    op.drop_constraint("uq_payments_mp_payment_id", "payments", type_="unique")
    for col in (
        "aprovado_em", "expira_em", "ticket_url", "qr_code_base64", "qr_code", "capturado",
        "valor_reembolsado", "tarifa_gateway", "taxa_cliente", "valor_servico", "mp_status_detail",
        "mp_status", "metodo", "tentativa", "idempotency_key", "mp_payment_id",
    ):
        op.drop_column("payments", col)
    # O valor CHARGED_BACK do enum fica: o Postgres não remove valores de enum.
