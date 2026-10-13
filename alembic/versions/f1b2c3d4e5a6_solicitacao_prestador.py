"""solicitacao direcionada a um prestador

Revision ID: f1b2c3d4e5a6
Revises: e8a2c4f6b1d3
Create Date: 2026-10-13 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'f1b2c3d4e5a6'
down_revision: Union[str, None] = 'e8a2c4f6b1d3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "solicitacoes",
        sa.Column("prestador_id", postgresql.UUID(as_uuid=False), sa.ForeignKey("prestadores.id"), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("solicitacoes", "prestador_id")
