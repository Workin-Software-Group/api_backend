import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.routers import proposals


class _EmptyResult:
    def scalar_one_or_none(self):
        return None


class ProposalsRouterTests(unittest.IsolatedAsyncioTestCase):
    async def test_accept_eagerly_loads_provider_and_user(self):
        db = SimpleNamespace(execute=AsyncMock(return_value=_EmptyResult()))

        response = await proposals.accept_proposal(
            "proposal-id",
            current_user=SimpleNamespace(id="user-id"),
            db=db,
        )

        statement = db.execute.await_args.args[0]
        loader_paths = [str(option.path) for option in statement._with_options]

        self.assertEqual(response.status_code, 404)
        self.assertTrue(
            any(
                "Proposta.prestador" in path and "Prestador.usuario" in path
                for path in loader_paths
            )
        )


if __name__ == "__main__":
    unittest.main()
