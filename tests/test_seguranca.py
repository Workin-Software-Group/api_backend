import json
import unittest
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import redis.asyncio as redis
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError

from app import main
from app.core.config import DEFAULT_JWT_SECRET, Settings
from app.routers import auth, chats
from app.schemas.proposals import CounterProposalCreate, ProposalCreate
from app.schemas.withdrawals import WithdrawalCreate
from app.services import login_limit


class FakeAsyncRedis:
    def __init__(self):
        self.data = {}

    async def get(self, key):
        return self.data.get(key)

    async def incr(self, key):
        self.data[key] = self.data.get(key, 0) + 1
        return self.data[key]

    async def expire(self, key, seconds):
        return True

    async def delete(self, key):
        self.data.pop(key, None)


class LoginLimitTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.redis = FakeAsyncRedis()
        p = patch.object(login_limit, "redis_client", self.redis)
        p.start()
        self.addCleanup(p.stop)

    async def test_blocks_account_after_max_failures_ignoring_case(self):
        for _ in range(5):
            self.assertFalse(await login_limit.is_blocked("Ana@Example.com", "1.1.1.1"))
            await login_limit.register_failure("ana@example.com", f"2.2.2.{_}")
        self.assertTrue(await login_limit.is_blocked("ANA@example.com", "9.9.9.9"))

    async def test_blocks_ip_trying_many_accounts(self):
        for i in range(30):
            await login_limit.register_failure(f"conta{i}@example.com", "1.1.1.1")
        self.assertTrue(await login_limit.is_blocked("outra@example.com", "1.1.1.1"))
        self.assertFalse(await login_limit.is_blocked("outra@example.com", "2.2.2.2"))

    async def test_success_clears_account_counter(self):
        for _ in range(4):
            await login_limit.register_failure("ana@example.com", "1.1.1.1")
        await login_limit.clear_account("ana@example.com")
        await login_limit.register_failure("ana@example.com", "1.1.1.1")
        self.assertFalse(await login_limit.is_blocked("ana@example.com", "1.1.1.1"))

    async def test_redis_down_does_not_stop_login(self):
        quebrado = MagicMock()
        quebrado.get = AsyncMock(side_effect=redis.ConnectionError("down"))
        quebrado.incr = AsyncMock(side_effect=redis.ConnectionError("down"))
        with patch.object(login_limit, "redis_client", quebrado):
            self.assertFalse(await login_limit.is_blocked("ana@example.com", "1.1.1.1"))
            await login_limit.register_failure("ana@example.com", "1.1.1.1")


class LoginRouteTests(unittest.IsolatedAsyncioTestCase):
    def _request(self, ip="200.1.1.1"):
        return SimpleNamespace(headers={"x-real-ip": ip}, client=SimpleNamespace(host="172.18.0.5"))

    async def test_blocked_login_never_touches_password(self):
        db = AsyncMock()
        with patch.object(auth.login_limit, "is_blocked", AsyncMock(return_value=True)) as blocked:
            response = await auth.login(SimpleNamespace(email="a@example.com", senha="x"), self._request(), db)

        self.assertEqual(response.status_code, 429)
        blocked.assert_awaited_once_with("a@example.com", "200.1.1.1")  # IP do cliente, não o do Nginx
        db.execute.assert_not_awaited()

    async def test_wrong_password_counts_failure(self):
        result = MagicMock()
        result.scalar_one_or_none = lambda: None
        db = AsyncMock()
        db.execute = AsyncMock(return_value=result)
        with patch.object(auth.login_limit, "is_blocked", AsyncMock(return_value=False)), \
             patch.object(auth.login_limit, "register_failure", AsyncMock()) as failure:
            response = await auth.login(SimpleNamespace(email="a@example.com", senha="x"), self._request(), db)

        self.assertEqual(response.status_code, 401)
        failure.assert_awaited_once_with("a@example.com", "200.1.1.1")


class MoneyInputTests(unittest.TestCase):
    def test_withdrawal_rejects_nan_infinity_negative_and_extra_decimals(self):
        for corpo in ('NaN', 'Infinity', '-50', '0', '20.001'):
            dados = json.loads(f'{{"valor": {corpo}, "conta_bancaria_id": "c"}}')
            with self.assertRaises(ValidationError, msg=corpo):
                WithdrawalCreate(**dados)

    def test_withdrawal_accepts_normal_values(self):
        self.assertEqual(WithdrawalCreate(valor=20.5, conta_bancaria_id="c").valor, Decimal("20.5"))
        self.assertEqual(WithdrawalCreate(valor="100.00", conta_bancaria_id="c").valor, Decimal("100.00"))

    def test_proposal_value_must_be_positive_with_two_decimals(self):
        for valor in (-10, 0, "1.234"):
            with self.assertRaises(ValidationError):
                ProposalCreate(solicitacao_id="s", valor=valor, prazo_dias=1, mensagem="m")
            with self.assertRaises(ValidationError):
                CounterProposalCreate(valor=valor, mensagem="m")
        self.assertEqual(
            ProposalCreate(solicitacao_id="s", valor=150.5, prazo_dias=1, mensagem="m").valor, Decimal("150.5")
        )


class ValidationResponseTests(unittest.IsolatedAsyncioTestCase):
    async def test_does_not_echo_input_and_survives_nan(self):
        erros = [{"type": "finite_number", "loc": ("body", "valor"), "msg": "invalido", "input": float("nan")}]
        response = await main.validation_exception_handler(None, RequestValidationError(erros))

        self.assertEqual(response.status_code, 422)
        self.assertEqual(
            json.loads(response.body),
            {"detail": [{"type": "finite_number", "loc": ["body", "valor"], "msg": "invalido"}]},
        )


class ProductionConfigTests(unittest.TestCase):
    def _settings(self, **kw):
        return Settings(_env_file=None, DATABASE_URL="postgresql+asyncpg://u:p@h/d", **kw)

    def test_refuses_default_jwt_secret_in_production(self):
        with self.assertRaises(ValidationError):
            self._settings(ENVIRONMENT="production", JWT_SECRET=DEFAULT_JWT_SECRET)

    def test_allows_custom_secret_in_production_and_default_in_dev(self):
        self._settings(ENVIRONMENT="production", JWT_SECRET="segredo-proprio-de-verdade")
        self._settings(ENVIRONMENT="development", JWT_SECRET=DEFAULT_JWT_SECRET)


class WebSocketAuthTests(unittest.IsolatedAsyncioTestCase):
    def test_prefers_authorization_header_over_url(self):
        ws = SimpleNamespace(headers={"authorization": "Bearer do-cabecalho"})
        self.assertEqual(chats._ws_token(ws, "da-url"), "do-cabecalho")

    def test_falls_back_to_url_for_old_app_versions(self):
        self.assertEqual(chats._ws_token(SimpleNamespace(headers={}), "da-url"), "da-url")

    async def _allowed(self, blacklisted=False, revoked=False, ativo=True):
        db = AsyncMock()
        db.scalar = AsyncMock(return_value=ativo)
        with patch.object(chats, "is_token_blacklisted", AsyncMock(return_value=blacklisted)), \
             patch.object(chats, "is_session_revoked", AsyncMock(return_value=revoked)):
            return await chats._ws_session_allowed(db, "t", "u", 1)

    async def test_session_checks(self):
        self.assertTrue(await self._allowed())
        self.assertFalse(await self._allowed(blacklisted=True))
        self.assertFalse(await self._allowed(revoked=True))
        self.assertFalse(await self._allowed(ativo=False))
        self.assertFalse(await self._allowed(ativo=None))


if __name__ == "__main__":
    unittest.main()
