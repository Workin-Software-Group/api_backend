"""add searchia conversations

Revision ID: 5d1d2c3b4a5f
Revises: 16f8a991efb8
Create Date: 2026-05-26 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "5d1d2c3b4a5f"
down_revision: Union[str, None] = "16f8a991efb8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "conversations",
        sa.Column("id", sa.UUID(as_uuid=False), nullable=False),
        sa.Column("session_id", sa.String(length=255), nullable=False),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("criado_em", sa.DateTime(), nullable=True),
        sa.CheckConstraint("role IN ('user','assistant','system')"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_conversations_session_id", "conversations", ["session_id"], unique=False)
    op.create_index("ix_conversations_criado_em", "conversations", ["criado_em"], unique=False)
    op.create_index(
        "conversations_session_id_idx",
        "conversations",
        ["session_id", "criado_em"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("conversations_session_id_idx", table_name="conversations")
    op.drop_index("ix_conversations_criado_em", table_name="conversations")
    op.drop_index("ix_conversations_session_id", table_name="conversations")
    op.drop_table("conversations")
