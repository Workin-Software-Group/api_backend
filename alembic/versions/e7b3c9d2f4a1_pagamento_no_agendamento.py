"""pagamento no agendamento: OS nasce AGUARDANDO_AGENDAMENTO e o cliente paga depois da data marcada

Fluxo: proposta aceita -> AGUARDANDO_AGENDAMENTO (chat liberado) -> prestador agenda ->
AGUARDANDO_PAGAMENTO -> Pix pago -> AGENDADO -> EM_ANDAMENTO -> CONCLUIDO -> FINALIZADO.

- CHECK de status em ordens_servico (só existia no model), já com o status novo.
- OS que aguardavam pagamento sem data marcada (fluxo antigo, pagar antes de agendar)
  passam a aguardar agendamento.
- Cria o chat das OS em aberto que ainda não têm (antes ele só nascia no pagamento).

Revision ID: e7b3c9d2f4a1
Revises: d6a1f3c8e2b7
Create Date: 2026-11-02 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = 'e7b3c9d2f4a1'
down_revision: Union[str, None] = 'd6a1f3c8e2b7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_STATUS = (
    "'AGUARDANDO_AGENDAMENTO','AGUARDANDO_PAGAMENTO','PAGAMENTO_CONFIRMADO','AGENDADO',"
    "'EM_ANDAMENTO','CONCLUIDO','FINALIZADO','CANCELADO','EM_DISPUTA'"
)


def upgrade() -> None:
    op.execute(
        """
        UPDATE ordens_servico o SET status = 'AGUARDANDO_AGENDAMENTO'
        WHERE o.status = 'AGUARDANDO_PAGAMENTO' AND o.data_agendada IS NULL
          AND NOT EXISTS (SELECT 1 FROM payments p WHERE p.order_id = o.id AND p.capturado)
        """
    )
    op.execute(
        """
        INSERT INTO chats (id, ordem_servico_id)
        SELECT gen_random_uuid(), o.id FROM ordens_servico o
        WHERE o.status NOT IN ('FINALIZADO', 'CANCELADO')
          AND NOT EXISTS (SELECT 1 FROM chats c WHERE c.ordem_servico_id = o.id)
        """
    )
    op.execute("ALTER TABLE ordens_servico DROP CONSTRAINT IF EXISTS ordens_servico_status_check")
    op.execute(f"ALTER TABLE ordens_servico ADD CONSTRAINT ordens_servico_status_check CHECK (status IN ({_STATUS}))")


def downgrade() -> None:
    op.execute("ALTER TABLE ordens_servico DROP CONSTRAINT IF EXISTS ordens_servico_status_check")
    op.execute("UPDATE ordens_servico SET status = 'AGUARDANDO_PAGAMENTO' WHERE status = 'AGUARDANDO_AGENDAMENTO'")
