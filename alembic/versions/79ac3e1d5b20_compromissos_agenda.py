"""Adiciona compromissos pessoais aos períodos da agenda."""

from alembic import op
import sqlalchemy as sa


revision = "79ac3e1d5b20"
down_revision = "c8d2e4f6a1b3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Bloqueios anteriores continuam com título nulo.
    op.add_column("bloqueios_agenda", sa.Column("titulo", sa.String(120)))
    op.add_column("bloqueios_agenda", sa.Column("local", sa.String(250)))
    op.add_column(
        "bloqueios_agenda",
        sa.Column("dia_inteiro", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    # Preserva os intervalos dos compromissos como bloqueios.
    op.execute("UPDATE bloqueios_agenda SET motivo = NULL WHERE titulo IS NOT NULL")
    op.drop_column("bloqueios_agenda", "dia_inteiro")
    op.drop_column("bloqueios_agenda", "local")
    op.drop_column("bloqueios_agenda", "titulo")
