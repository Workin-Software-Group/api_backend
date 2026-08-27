"""add address label and primary flag

Revision ID: 7e8f9a0b1c2d
Revises: 5d1d2c3b4a5f
"""
from alembic import op

revision = "7e8f9a0b1c2d"
down_revision = "9b3f6d2a7c14"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE enderecos ADD COLUMN IF NOT EXISTS apelido VARCHAR(100)"
    )
    op.execute(
        "ALTER TABLE enderecos ADD COLUMN IF NOT EXISTS "
        "is_principal BOOLEAN NOT NULL DEFAULT FALSE"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE enderecos DROP COLUMN IF EXISTS is_principal")
    op.execute("ALTER TABLE enderecos DROP COLUMN IF EXISTS apelido")
