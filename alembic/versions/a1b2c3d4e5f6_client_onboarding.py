"""Persist client CPF and onboarding completion."""
from alembic import op

revision = "a1b2c3d4e5f6"
down_revision = "d4f7b1c9e205"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS cpf VARCHAR(11)")
    op.execute("ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS onboarding_cliente_concluido BOOLEAN NOT NULL DEFAULT FALSE")
    # Existing clients already saved their address, but the old API discarded CPF.
    op.execute("UPDATE usuarios SET onboarding_cliente_concluido = TRUE WHERE tipo_usuario IN ('CLIENTE', 'AMBOS') AND EXISTS (SELECT 1 FROM enderecos WHERE enderecos.usuario_id = usuarios.id)")


def downgrade():
    op.drop_column("usuarios", "onboarding_cliente_concluido")
    op.drop_column("usuarios", "cpf")
