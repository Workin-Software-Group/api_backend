"""Recovery marker for an existing database revision with no source file.

The original migration could not be found in local or fetched Git history.
The affected database already records d4f7b1c9e205 and contains the known
predecessor schema, including conversations and address label/primary columns.
This is a recovery boundary, not a reconstruction of unknown original DDL.
No schema operations are attributed to the missing migration.
"""
from alembic import op
import sqlalchemy as sa

revision = "d4f7b1c9e205"
down_revision = "7e8f9a0b1c2d"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    required = {
        "conversations": {"id", "session_id", "role", "content", "criado_em"},
        "enderecos": {"apelido", "is_principal"},
    }
    for table, columns in required.items():
        existing = {column["name"] for column in inspector.get_columns(table)}
        if not columns <= existing:
            raise RuntimeError(f"Missing predecessor columns in {table}")


def downgrade():
    raise RuntimeError("Cannot undo an unknown original migration; restore its source before downgrading.")
