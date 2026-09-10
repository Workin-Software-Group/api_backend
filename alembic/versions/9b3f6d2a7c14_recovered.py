"""Recovery marker for a database revision applied manually.

The database already records this revision, but its original migration file
is not present in this checkout. This no-op restores the Alembic chain.
"""
revision = "9b3f6d2a7c14"
down_revision = "5d1d2c3b4a5f"
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
