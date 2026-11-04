"""payments: created_at/updated_at passam a usar now() de verdade

O default estava como o texto 'now()', que o Postgres resolveu uma vez só, ao criar a tabela:
toda cobrança nascia com a mesma data fixa. Corrige o default e recupera a data das cobranças
já criadas pela expiração do Pix (criação + 30 minutos).

Revision ID: b4e6c8d0f2a3
Revises: a3d5f7b9c1e2
Create Date: 2026-11-04 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'b4e6c8d0f2a3'
down_revision: Union[str, None] = 'a3d5f7b9c1e2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE payments ALTER COLUMN created_at SET DEFAULT now()")
    op.execute("ALTER TABLE payments ALTER COLUMN updated_at SET DEFAULT now()")
    # Só mexe em quem ficou com a data fixa: criação muito anterior à expiração do Pix.
    op.execute(
        """
        UPDATE payments SET created_at = expira_em - interval '30 minutes'
        WHERE expira_em IS NOT NULL AND created_at < expira_em - interval '1 day'
        """
    )
    op.execute("UPDATE payments SET updated_at = created_at WHERE updated_at < created_at")


def downgrade() -> None:
    # A data fixa antiga era um defeito: não há o que restaurar.
    pass
