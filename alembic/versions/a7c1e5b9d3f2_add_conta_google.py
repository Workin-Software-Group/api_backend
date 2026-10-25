"""add usuarios.conta_google

Revision ID: a7c1e5b9d3f2
Revises: f2b7c9d1e4a8
"""
from alembic import op
import sqlalchemy as sa

revision = "a7c1e5b9d3f2"
down_revision = "f2b7c9d1e4a8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "usuarios",
        sa.Column("conta_google", sa.Boolean(), nullable=False, server_default="false"),
    )


def downgrade() -> None:
    op.drop_column("usuarios", "conta_google")
