"""Agenda pessoal do cliente e data de atendimento da solicitação."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "2bd6af01c784"
down_revision = "79ac3e1d5b20"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("bloqueios_agenda", sa.Column("cliente_id", UUID()))
    op.create_foreign_key(
        "fk_bloqueios_agenda_cliente_id", "bloqueios_agenda", "usuarios",
        ["cliente_id"], ["id"], ondelete="CASCADE",
    )
    op.create_index("ix_bloqueios_agenda_cliente_id", "bloqueios_agenda", ["cliente_id"])
    op.add_column("solicitacoes", sa.Column("data_atendimento", sa.Date()))
    op.add_column("solicitacoes", sa.Column("hora_atendimento", sa.Time()))


def downgrade() -> None:
    op.drop_column("solicitacoes", "hora_atendimento")
    op.drop_column("solicitacoes", "data_atendimento")
    op.execute("DELETE FROM bloqueios_agenda WHERE cliente_id IS NOT NULL")
    op.drop_index("ix_bloqueios_agenda_cliente_id", table_name="bloqueios_agenda")
    op.drop_constraint("fk_bloqueios_agenda_cliente_id", "bloqueios_agenda", type_="foreignkey")
    op.drop_column("bloqueios_agenda", "cliente_id")
