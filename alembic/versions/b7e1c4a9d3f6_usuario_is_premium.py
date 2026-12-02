"""usuario is_premium

Assinante premium. O app só lê; o pagamento ainda não grava este campo.

Revision ID: b7e1c4a9d3f6
Revises: c4b8e1a9d2f7
Create Date: 2026-11-27 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b7e1c4a9d3f6"
down_revision: Union[str, None] = "c4b8e1a9d2f7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "usuarios",
        sa.Column("is_premium", sa.Boolean(), nullable=False, server_default="false"),
    )


def downgrade() -> None:
    op.drop_column("usuarios", "is_premium")
