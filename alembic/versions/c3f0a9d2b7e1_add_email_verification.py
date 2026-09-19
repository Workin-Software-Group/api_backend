"""add email verification fields to usuarios

Revision ID: c3f0a9d2b7e1
Revises: 801278a5da0b
Create Date: 2026-09-18 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c3f0a9d2b7e1'
down_revision: Union[str, None] = '801278a5da0b'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("usuarios", sa.Column("email_verificado", sa.Boolean(), nullable=True))
    op.add_column("usuarios", sa.Column("verification_code", sa.String(length=255), nullable=True))
    op.add_column("usuarios", sa.Column("verification_code_expires", sa.DateTime(), nullable=True))

    # Grandfather: contas já existentes continuam podendo logar sem
    # precisar verificar o e-mail retroativamente. Só cadastros novos,
    # a partir daqui, exigem verificação.
    op.execute("UPDATE usuarios SET email_verificado = true")

    op.alter_column("usuarios", "email_verificado", nullable=False, server_default="false")


def downgrade() -> None:
    op.drop_column("usuarios", "verification_code_expires")
    op.drop_column("usuarios", "verification_code")
    op.drop_column("usuarios", "email_verificado")
