"""solicitacao_fotos: fotos opcionais do serviço anexadas pelo cliente

Revision ID: a9c3e7b1d5f2
Revises: b8e4c2a1d6f3
Create Date: 2026-10-31 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'a9c3e7b1d5f2'
down_revision: Union[str, None] = 'b8e4c2a1d6f3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "solicitacao_fotos",
        sa.Column("id", postgresql.UUID(as_uuid=False), primary_key=True),
        sa.Column(
            "solicitacao_id",
            postgresql.UUID(as_uuid=False),
            sa.ForeignKey("solicitacoes.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("criado_em", sa.DateTime(), server_default=sa.func.now()),
    )
    op.create_index("ix_solicitacao_fotos_solicitacao_id", "solicitacao_fotos", ["solicitacao_id"])


def downgrade() -> None:
    op.drop_index("ix_solicitacao_fotos_solicitacao_id", table_name="solicitacao_fotos")
    op.drop_table("solicitacao_fotos")
