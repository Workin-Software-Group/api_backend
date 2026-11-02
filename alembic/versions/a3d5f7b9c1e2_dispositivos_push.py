"""tokens FCM dos aparelhos (push)

Revision ID: a3d5f7b9c1e2
Revises: f9d4a2b6c8e3
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "a3d5f7b9c1e2"
down_revision = "f9d4a2b6c8e3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "dispositivos_push",
        sa.Column("id", postgresql.UUID(as_uuid=False), primary_key=True),
        sa.Column("usuario_id", postgresql.UUID(as_uuid=False), sa.ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False),
        sa.Column("token", sa.String(512), nullable=False),
        sa.Column("plataforma", sa.String(20)),
        sa.Column("atualizado_em", sa.DateTime(), server_default=sa.func.now()),
        sa.UniqueConstraint("token"),
    )
    op.create_index("ix_dispositivos_push_usuario_id", "dispositivos_push", ["usuario_id"])
    # Mesmo padrão de c5d8e2f4a6b1: tabelas novas nascem sem acesso para anon/authenticated do Supabase.
    op.execute("ALTER TABLE dispositivos_push ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.drop_index("ix_dispositivos_push_usuario_id", table_name="dispositivos_push")
    op.drop_table("dispositivos_push")
