"""chave Pix de recebimento: tipo da chave, carência para sacar e remoção lógica

- tipo_chave_pix: CPF, CNPJ, EMAIL, CELULAR ou ALEATORIA.
- liberada_em: até quando a chave não aceita saque (carência depois de trocar).
- removida_em: remoção lógica. A linha fica para os saques que apontam para ela e para a carência
  valer mesmo se o usuário apagar a chave antes de cadastrar outra.

Revision ID: d8a2f5c1b7e4
Revises: b4e6c8d0f2a3
Create Date: 2026-11-05 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd8a2f5c1b7e4'
down_revision: Union[str, None] = 'b4e6c8d0f2a3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("contas_bancarias", sa.Column("tipo_chave_pix", sa.String(20), nullable=True))
    op.add_column("contas_bancarias", sa.Column("liberada_em", sa.DateTime(), nullable=True))
    op.add_column("contas_bancarias", sa.Column("removida_em", sa.DateTime(), nullable=True))
    # Uma chave ativa por usuário.
    op.create_index(
        "uq_contas_bancarias_ativa", "contas_bancarias", ["usuario_id"], unique=True,
        postgresql_where=sa.text("removida_em IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_contas_bancarias_ativa", table_name="contas_bancarias")
    op.drop_column("contas_bancarias", "removida_em")
    op.drop_column("contas_bancarias", "liberada_em")
    op.drop_column("contas_bancarias", "tipo_chave_pix")
