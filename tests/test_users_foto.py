import io
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import UploadFile

from app.routers import users


class UploadFotoPerfilTests(unittest.IsolatedAsyncioTestCase):
    async def test_cliente_receives_public_url(self):
        cliente = SimpleNamespace(id="cliente-1", tipo_usuario="CLIENTE")
        arquivo = UploadFile(file=io.BytesIO(b"jpeg"), filename="foto.jpg")

        with patch(
            "app.routers.users.storage.upload_file",
            AsyncMock(return_value="cliente-1/abc.jpg"),
        ), patch.object(users.storage.settings, "SUPABASE_URL", "https://proj.supabase.co"):
            response = await users.upload_foto_perfil(file=arquivo, current_user=cliente)

        self.assertEqual(response.status_code, 200)
        data = json.loads(response.body)["data"]
        self.assertEqual(data["path"], "cliente-1/abc.jpg")
        self.assertEqual(
            data["url"],
            "https://proj.supabase.co/storage/v1/object/public/portfolio/cliente-1/abc.jpg",
        )

    async def test_prestador_uses_the_same_endpoint(self):
        prestador = SimpleNamespace(id="prestador-1", tipo_usuario="PRESTADOR")
        arquivo = UploadFile(file=io.BytesIO(b"jpeg"), filename="foto.jpg")
        upload = AsyncMock(return_value="prestador-1/abc.jpg")

        with patch("app.routers.users.storage.upload_file", upload), patch.object(
            users.storage.settings, "SUPABASE_URL", "https://proj.supabase.co"
        ):
            response = await users.upload_foto_perfil(file=arquivo, current_user=prestador)

        upload.assert_awaited_once_with("perfil", "prestador-1", arquivo)
        self.assertEqual(response.status_code, 200)


if __name__ == "__main__":
    unittest.main()
