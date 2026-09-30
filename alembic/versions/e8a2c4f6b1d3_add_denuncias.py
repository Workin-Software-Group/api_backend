"""add denuncias table

Revision ID: e8a2c4f6b1d3
Revises: c3f0a9d2b7e1
Create Date: 2026-09-29 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'e8a2c4f6b1d3'
down_revision: Union[str, None] = 'c3f0a9d2b7e1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "denuncias",
        sa.Column("id", postgresql.UUID(as_uuid=False), primary_key=True),
        sa.Column("denunciante_id", postgresql.UUID(as_uuid=False), sa.ForeignKey("usuarios.id"), nullable=False),
        sa.Column("prestador_id", postgresql.UUID(as_uuid=False), sa.ForeignKey("prestadores.id"), nullable=False),
        sa.Column("motivo", sa.String(length=50), nullable=False),
        sa.Column("descricao", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="PENDENTE"),
        sa.Column("criado_em", sa.DateTime(), server_default=sa.func.now()),
    )
    op.create_index("ix_denuncias_prestador_id", "denuncias", ["prestador_id"])


def downgrade() -> None:
    op.drop_index("ix_denuncias_prestador_id", table_name="denuncias")
    op.drop_table("denuncias")
