"""revisoes_foto: fila de moderação de foto de perfil e capa do prestador

Revision ID: b2d6f8a1c3e5
Revises: c4b8e1a9d2f7
Create Date: 2026-11-27 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = 'b2d6f8a1c3e5'
down_revision: Union[str, None] = 'c4b8e1a9d2f7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "revisoes_foto",
        sa.Column("id", postgresql.UUID(as_uuid=False), primary_key=True),
        sa.Column("usuario_id", postgresql.UUID(as_uuid=False), sa.ForeignKey("usuarios.id"), nullable=False),
        sa.Column("prestador_id", postgresql.UUID(as_uuid=False), sa.ForeignKey("prestadores.id"), nullable=True),
        sa.Column("tipo", sa.String(length=10), nullable=False),
        sa.Column("foto", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="PENDENTE"),
        sa.Column("motivo", sa.Text(), nullable=True),
        sa.Column("revisado_por", postgresql.UUID(as_uuid=False), sa.ForeignKey("usuarios.id"), nullable=True),
        sa.Column("revisado_em", sa.DateTime(), nullable=True),
        sa.Column("criado_em", sa.DateTime(), server_default=sa.func.now()),
        sa.CheckConstraint("tipo IN ('PERFIL','CAPA')", name="ck_revisoes_foto_tipo"),
        sa.CheckConstraint(
            "status IN ('PENDENTE','APROVADA','RECUSADA','SUBSTITUIDA')", name="ck_revisoes_foto_status"
        ),
    )
    op.create_index("ix_revisoes_foto_usuario_id", "revisoes_foto", ["usuario_id"])
    op.create_index("ix_revisoes_foto_criado_em", "revisoes_foto", ["criado_em"])


def downgrade() -> None:
    op.drop_index("ix_revisoes_foto_criado_em", table_name="revisoes_foto")
    op.drop_index("ix_revisoes_foto_usuario_id", table_name="revisoes_foto")
    op.drop_table("revisoes_foto")
