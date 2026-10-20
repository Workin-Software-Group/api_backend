"""admin controls: bloqueio de conta bancaria, responsavel de disputa, resolucao de denuncia, notificacao AVISO_ADMIN

Revision ID: f2b7c9d1e4a8
Revises: f1b2c3d4e5a6
Create Date: 2026-10-19 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'f2b7c9d1e4a8'
down_revision: Union[str, None] = 'f1b2c3d4e5a6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_TIPOS_ANTIGOS = (
    "'PROPOSTA_RECEBIDA','PROPOSTA_ACEITA','PROPOSTA_RECUSADA','CONTRAPROPOSTA',"
    "'NOVA_MENSAGEM','OS_AGENDADA','OS_EM_ANDAMENTO','OS_CONCLUIDA','PAGAMENTO_RECEBIDO',"
    "'PAGAMENTO_LIBERADO','NOVA_AVALIACAO','DISPUTA_ABERTA','DISPUTA_RESOLVIDA',"
    "'KYC_APROVADO','KYC_RECUSADO','NOVA_SOLICITACAO','SOLICITACAO_CANCELADA','OS_CANCELADA'"
)
_TIPOS_NOVOS = _TIPOS_ANTIGOS + ",'AVISO_ADMIN'"


def upgrade() -> None:
    op.add_column(
        "contas_bancarias",
        sa.Column("is_bloqueada", sa.Boolean(), nullable=False, server_default="false"),
    )

    op.add_column(
        "disputas",
        sa.Column("responsavel_id", postgresql.UUID(as_uuid=False), sa.ForeignKey("usuarios.id"), nullable=True),
    )

    op.add_column("denuncias", sa.Column("observacao", sa.Text(), nullable=True))
    op.add_column(
        "denuncias",
        sa.Column("resolvido_por", postgresql.UUID(as_uuid=False), sa.ForeignKey("usuarios.id"), nullable=True),
    )
    op.add_column("denuncias", sa.Column("resolvido_em", sa.DateTime(), nullable=True))
    op.create_index("ix_denuncias_status", "denuncias", ["status"])

    # A constraint pode não existir no banco (a migration inicial não a criou), por isso o IF EXISTS.
    op.execute("ALTER TABLE notificacoes DROP CONSTRAINT IF EXISTS notificacoes_tipo_check")
    op.execute(f"ALTER TABLE notificacoes ADD CONSTRAINT notificacoes_tipo_check CHECK (tipo IN ({_TIPOS_NOVOS}))")

    # Consultas de auditoria e de mensagens bloqueadas filtram por estes campos.
    op.create_index("ix_logs_atividade_entidade", "logs_atividade", ["entidade", "entidade_id"])
    op.create_index("ix_logs_atividade_acao", "logs_atividade", ["acao", "criado_em"])


def downgrade() -> None:
    op.drop_index("ix_logs_atividade_acao", table_name="logs_atividade")
    op.drop_index("ix_logs_atividade_entidade", table_name="logs_atividade")

    op.execute("ALTER TABLE notificacoes DROP CONSTRAINT IF EXISTS notificacoes_tipo_check")
    # NOT VALID: não falha se já existirem notificações AVISO_ADMIN gravadas.
    op.execute(
        f"ALTER TABLE notificacoes ADD CONSTRAINT notificacoes_tipo_check CHECK (tipo IN ({_TIPOS_ANTIGOS})) NOT VALID"
    )

    op.drop_index("ix_denuncias_status", table_name="denuncias")
    op.drop_column("denuncias", "resolvido_em")
    op.drop_column("denuncias", "resolvido_por")
    op.drop_column("denuncias", "observacao")

    op.drop_column("disputas", "responsavel_id")
    op.drop_column("contas_bancarias", "is_bloqueada")
