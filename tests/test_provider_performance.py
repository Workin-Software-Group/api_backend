import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

from sqlalchemy import create_engine

from app.models.models import OrdemServico, Proposta
from app.routers.providers import _desempenho_prestador


class DesempenhoPrestadorTests(unittest.IsolatedAsyncioTestCase):
    async def test_conta_ordens_concluidas_e_propostas_decididas_do_prestador(self):
        prestador_id = str(uuid4())
        outro_id = str(uuid4())
        sem_decisoes_id = str(uuid4())
        ordens = OrdemServico.__table__
        propostas = Proposta.__table__
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)

        with engine.begin() as conn:
            ordens.create(conn)
            propostas.create(conn)
            conn.execute(
                ordens.insert(),
                [
                    {"prestador_id": prestador_id, "status": status}
                    for status in ("CONCLUIDO", "FINALIZADO", "CANCELADO", "AGENDADO")
                ]
                + [{"prestador_id": outro_id, "status": "CONCLUIDO"}],
            )
            conn.execute(
                propostas.insert(),
                [
                    {"prestador_id": prestador_id, "status": status}
                    for status in ("ACEITA", "RECUSADA", "RECUSADA", "ENVIADA", "CANCELADA")
                ]
                + [
                    {"prestador_id": outro_id, "status": "RECUSADA"},
                    {"prestador_id": sem_decisoes_id, "status": "CONTRAPROPOSTA"},
                ],
            )
            db = SimpleNamespace(execute=AsyncMock(side_effect=conn.execute))

            self.assertEqual(
                await _desempenho_prestador(db, prestador_id),
                {"servicos_concluidos": 2, "taxa_aceite": 33.3},
            )
            self.assertEqual(
                await _desempenho_prestador(db, outro_id),
                {"servicos_concluidos": 1, "taxa_aceite": 0.0},
            )
            self.assertEqual(
                await _desempenho_prestador(db, sem_decisoes_id),
                {"servicos_concluidos": 0, "taxa_aceite": None},
            )
