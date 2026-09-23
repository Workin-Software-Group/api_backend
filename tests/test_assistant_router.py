import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx

from app.routers import assistant


class AssistantRouterTests(unittest.IsolatedAsyncioTestCase):
    def test_builds_searchia_url_without_duplicate_slashes(self):
        with patch.object(
            assistant.settings,
            "SEARCHIA_BASE_URL",
            "http://searchia:8000/",
        ):
            self.assertEqual(
                assistant._searchia_url("/search/providers"),
                "http://searchia:8000/search/providers",
            )

    def test_rejects_session_from_another_user(self):
        response = assistant._validate_session_owner(
            "user-outro-search",
            SimpleNamespace(id="usuario-atual"),
        )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(json.loads(response.body)["error"]["code"], "INVALID_SESSION")

    async def test_wraps_successful_searchia_response(self):
        upstream = httpx.Response(
            200,
            json={"response": "ok", "session_id": "user-1-search", "providers": []},
        )

        with patch(
            "app.routers.assistant.httpx.AsyncClient",
        ) as client_class:
            client_class.return_value.__aenter__.return_value.post = AsyncMock(
                return_value=upstream
            )
            response = await assistant._post_to_searchia(
                "/search/providers",
                {"message": "eletricista", "session_id": "user-1-search"},
            )

        body = json.loads(response.body)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["data"]["response"], "ok")

    async def test_maps_searchia_timeout_to_gateway_timeout(self):
        with patch(
            "app.routers.assistant.httpx.AsyncClient",
        ) as client_class:
            client_class.return_value.__aenter__.return_value.post = AsyncMock(
                side_effect=httpx.ReadTimeout("timeout")
            )
            response = await assistant._post_to_searchia(
                "/chat/",
                {"message": "teste", "session_id": "user-1-chat"},
            )

        body = json.loads(response.body)
        self.assertEqual(response.status_code, 504)
        self.assertEqual(body["error"]["code"], "SEARCHIA_TIMEOUT")


if __name__ == "__main__":
    unittest.main()
