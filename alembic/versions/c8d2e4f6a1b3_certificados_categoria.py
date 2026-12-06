"""certificados por categoria e notificacao de aprovacao

Revision ID: c8d2e4f6a1b3
Revises: b7e1c4a9d3f6, b2d6f8a1c3e5
Create Date: 2026-11-29 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "c8d2e4f6a1b3"
down_revision: tuple[str, str] = ("b7e1c4a9d3f6", "b2d6f8a1c3e5")
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_TIPOS_ANTIGOS = (
    "'PROPOSTA_RECEBIDA','PROPOSTA_ACEITA','PROPOSTA_RECUSADA','CONTRAPROPOSTA',"
    "'NOVA_MENSAGEM','OS_AGENDADA','OS_EM_ANDAMENTO','OS_CONCLUIDA','PAGAMENTO_RECEBIDO',"
    "'PAGAMENTO_LIBERADO','NOVA_AVALIACAO','DISPUTA_ABERTA','DISPUTA_RESOLVIDA',"
    "'KYC_APROVADO','KYC_RECUSADO','NOVA_SOLICITACAO','SOLICITACAO_CANCELADA','OS_CANCELADA',"
    "'AVISO_ADMIN'"
)
_TIPOS_NOVOS = _TIPOS_ANTIGOS + ",'CERTIFICADO_APROVADO','CERTIFICADO_RECUSADO'"


def upgrade() -> None:
    op.create_table(
        "certificados",
        sa.Column("id", postgresql.UUID(as_uuid=False), primary_key=True),
        sa.Column(
            "prestador_id",
            postgresql.UUID(as_uuid=False),
            sa.ForeignKey("prestadores.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "categoria_id",
            postgresql.UUID(as_uuid=False),
            sa.ForeignKey("categorias.id"),
            nullable=False,
        ),
        sa.Column("arquivo_url", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="PENDENTE"),
        sa.Column("motivo_recusa", sa.Text(), nullable=True),
        sa.Column("revisado_por", postgresql.UUID(as_uuid=False), sa.ForeignKey("usuarios.id"), nullable=True),
        sa.Column("revisado_em", sa.DateTime(), nullable=True),
        sa.Column("criado_em", sa.DateTime(), server_default=sa.func.now()),
        sa.CheckConstraint(
            "status IN ('PENDENTE','APROVADO','RECUSADO','SUBSTITUIDO')",
            name="certificados_status_check",
        ),
    )
    op.create_index("ix_certificados_prestador_id", "certificados", ["prestador_id"])
    op.create_index("ix_certificados_categoria_id", "certificados", ["categoria_id"])
    op.create_index(
        "uq_certificados_pendente",
        "certificados",
        ["prestador_id", "categoria_id"],
        unique=True,
        postgresql_where=sa.text("status = 'PENDENTE'"),
    )
    op.create_index(
        "uq_certificados_aprovado",
        "certificados",
        ["prestador_id", "categoria_id"],
        unique=True,
        postgresql_where=sa.text("status = 'APROVADO'"),
    )
    op.execute("ALTER TABLE notificacoes DROP CONSTRAINT IF EXISTS notificacoes_tipo_check")
    op.execute(f"ALTER TABLE notificacoes ADD CONSTRAINT notificacoes_tipo_check CHECK (tipo IN ({_TIPOS_NOVOS}))")


def downgrade() -> None:
    op.execute("ALTER TABLE notificacoes DROP CONSTRAINT IF EXISTS notificacoes_tipo_check")
    op.execute(
        "UPDATE notificacoes "
        "SET tipo = 'AVISO_ADMIN', entidade = NULL, entidade_id = NULL "
        "WHERE tipo IN ('CERTIFICADO_APROVADO', 'CERTIFICADO_RECUSADO')"
    )
    op.execute(
        "ALTER TABLE notificacoes ADD CONSTRAINT notificacoes_tipo_check "
        f"CHECK (tipo IN ({_TIPOS_ANTIGOS}))"
    )
    op.drop_index("uq_certificados_aprovado", table_name="certificados")
    op.drop_index("uq_certificados_pendente", table_name="certificados")
    op.drop_index("ix_certificados_categoria_id", table_name="certificados")
    op.drop_index("ix_certificados_prestador_id", table_name="certificados")
    op.drop_table("certificados")
