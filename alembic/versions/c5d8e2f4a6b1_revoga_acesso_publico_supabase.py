"""revoga acesso dos papéis públicos do Supabase (anon/authenticated) e liga RLS

O backend acessa o banco como `postgres` (dono das tabelas, BYPASSRLS) e a
Landing Page usa `service_role` (BYPASSRLS). Nenhum cliente usa a chave anon,
mas ela é pública por definição: com os grants padrão do Supabase e RLS
desligado, qualquer um com essa chave lia e alterava usuários, carteiras,
pagamentos e saques pela API REST do Supabase.

Todos os comandos são idempotentes: podem rodar de novo sem efeito colateral.

Revision ID: c5d8e2f4a6b1
Revises: a9c3e7b1d5f2
Create Date: 2026-11-01 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'c5d8e2f4a6b1'
down_revision: Union[str, None] = 'a9c3e7b1d5f2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# Um comando por execute: o asyncpg não aceita vários comandos num único statement.
UPGRADE_SQL = [
    "REVOKE ALL ON ALL TABLES IN SCHEMA public FROM anon, authenticated",
    "REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM anon, authenticated",
    "REVOKE ALL ON ALL FUNCTIONS IN SCHEMA public FROM anon, authenticated",
    # Tabelas criadas daqui em diante (pelo Alembic, como postgres) também nascem fechadas.
    "ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public REVOKE ALL ON TABLES FROM anon, authenticated",
    "ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public REVOKE ALL ON SEQUENCES FROM anon, authenticated",
    "ALTER DEFAULT PRIVILEGES FOR ROLE postgres IN SCHEMA public REVOKE ALL ON FUNCTIONS FROM anon, authenticated",
    # Políticas criadas manualmente para inserção anônima; a Landing Page grava via service_role.
    'DROP POLICY IF EXISTS "landing pode inserir pre-cadastro" ON public.pre_cadastro_clientes',
    'DROP POLICY IF EXISTS "landing pode inserir pre-cadastro" ON public.pre_cadastro_prestadores',
    # Segunda barreira: mesmo que um grant volte por engano, sem política nada é acessível.
    """
DO $$
DECLARE t record;
BEGIN
  FOR t IN SELECT tablename FROM pg_tables WHERE schemaname = 'public' LOOP
    EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', t.tablename);
  END LOOP;
END $$
""",
]


def upgrade() -> None:
    for stmt in UPGRADE_SQL:
        op.execute(stmt)


def downgrade() -> None:
    # Intencionalmente sem reversão: devolver acesso total aos papéis públicos reabriria a brecha.
    # Se algum cliente passar a precisar da API do Supabase, crie grants e políticas específicos.
    pass
