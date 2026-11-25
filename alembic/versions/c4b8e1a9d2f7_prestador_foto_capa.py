"""capa do perfil profissional

Guarda o caminho da imagem no bucket, no prestador. A foto de perfil
continua no usuário.

Revision ID: c4b8e1a9d2f7
Revises: d8a2f5c1b7e4
Create Date: 2026-11-16 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c4b8e1a9d2f7"
down_revision: Union[str, None] = "d8a2f5c1b7e4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("prestadores", sa.Column("foto_capa", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("prestadores", "foto_capa")
