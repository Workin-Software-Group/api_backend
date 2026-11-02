"""lembrete de pagamento: marca quando o cliente foi avisado de pagar antes da data agendada

Revision ID: f9d4a2b6c8e3
Revises: e7b3c9d2f4a1
Create Date: 2026-11-02 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f9d4a2b6c8e3'
down_revision: Union[str, None] = 'e7b3c9d2f4a1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("ordens_servico", sa.Column("lembrete_pagamento_em", sa.DateTime(), nullable=True))
    # O job de lembrete/cancelamento filtra por status e data agendada.
    op.create_index("ix_ordens_servico_status_agendada", "ordens_servico", ["status", "data_agendada"])


def downgrade() -> None:
    op.drop_index("ix_ordens_servico_status_agendada", table_name="ordens_servico")
    op.drop_column("ordens_servico", "lembrete_pagamento_em")
