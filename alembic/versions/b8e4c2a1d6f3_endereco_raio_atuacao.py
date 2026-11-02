"""add enderecos.raio_atuacao_km

Revision ID: b8e4c2a1d6f3
Revises: a7c1e5b9d3f2
"""
from alembic import op
import sqlalchemy as sa

revision = "b8e4c2a1d6f3"
down_revision = "a7c1e5b9d3f2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "enderecos",
        sa.Column(
            "raio_atuacao_km",
            sa.Integer(),
            nullable=False,
            server_default="10",
        ),
    )


def downgrade() -> None:
    op.drop_column("enderecos", "raio_atuacao_km")
