import io
import json
import unittest
from unittest.mock import AsyncMock, patch

from fastapi import UploadFile

from app.services import storage

JPEG_HEADER = b"\xff\xd8\xff\xe0" + b"\x00" * 16
PNG_HEADER = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
FAKE_EXE = b"MZ\x90\x00\x03\x00\x00\x00\x04\x00\x00\x00\xff\xff\x00\x00"


def _upload(content: bytes, filename: str = "arquivo.jpg") -> UploadFile:
    return UploadFile(file=io.BytesIO(content), filename=filename)


class DetectMimeTests(unittest.TestCase):
    def test_detects_jpeg(self):
        self.assertEqual(storage._detect_mime(JPEG_HEADER), "image/jpeg")

    def test_detects_png(self):
        self.assertEqual(storage._detect_mime(PNG_HEADER), "image/png")

    def test_unknown_signature_returns_none(self):
        self.assertIsNone(storage._detect_mime(FAKE_EXE))


class IsLegacyMockUrlTests(unittest.TestCase):
    def test_flags_old_mock_url(self):
        self.assertTrue(
            storage.is_legacy_mock_url("https://api.appworkin.com.br/uploads/user-1/file-1")
        )

    def test_ignores_real_path(self):
        self.assertFalse(storage.is_legacy_mock_url("user-1/abc123.jpg"))

    def test_ignores_none(self):
        self.assertFalse(storage.is_legacy_mock_url(None))


class UploadFileTests(unittest.IsolatedAsyncioTestCase):
    async def test_valid_portfolio_upload_returns_path_and_public_url(self):
        with patch.object(storage.settings, "SUPABASE_URL", "https://proj.supabase.co"), patch.object(
            storage.settings, "SUPABASE_SERVICE_ROLE_KEY", "service-key"
        ), patch("app.services.storage.httpx.AsyncClient") as client_class:
            client_class.return_value.__aenter__.return_value.post = AsyncMock(
                return_value=_fake_response(200)
            )
            path = await storage.upload_file("portfolio", "user-1", _upload(JPEG_HEADER))
            public_url = storage.get_public_url(path)

        self.assertTrue(path.startswith("user-1/"))
        self.assertTrue(path.endswith(".jpg"))
        self.assertEqual(
            public_url, f"https://proj.supabase.co/storage/v1/object/public/portfolio/{path}"
        )

    async def test_profile_photo_is_stored_in_public_portfolio_bucket(self):
        post = AsyncMock(return_value=_fake_response(200))
        with patch.object(storage.settings, "SUPABASE_URL", "https://proj.supabase.co"), patch.object(
            storage.settings, "SUPABASE_SERVICE_ROLE_KEY", "service-key"
        ), patch("app.services.storage.httpx.AsyncClient") as client_class:
            client_class.return_value.__aenter__.return_value.post = post
            path = await storage.upload_file("perfil", "cliente-1", _upload(JPEG_HEADER))
            public_url = storage.get_public_url(path)

        destino = post.await_args.args[0]
        self.assertIn("/storage/v1/object/portfolio/cliente-1/", destino)
        self.assertNotIn("/object/perfil/", destino)
        self.assertTrue(path.startswith("cliente-1/"))
        self.assertTrue(path.endswith(".jpg"))
        self.assertEqual(
            public_url,
            f"https://proj.supabase.co/storage/v1/object/public/portfolio/{path}",
        )

    async def test_profile_photo_rejects_video(self):
        video = b"\x00\x00\x00\x18ftyp" + b"\x00" * 16
        with self.assertRaises(storage.AppError) as ctx:
            await storage.upload_file("perfil", "cliente-1", _upload(video, "foto.mp4"))
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertEqual(ctx.exception.error_code, "INVALID_FILE_TYPE")

    async def test_fake_extension_content_rejected(self):
        with self.assertRaises(storage.AppError) as ctx:
            await storage.upload_file("portfolio", "user-1", _upload(FAKE_EXE, "foto.jpg"))
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertEqual(ctx.exception.error_code, "INVALID_FILE_TYPE")

    async def test_kyc_file_too_large_rejected(self):
        oversized = b"%PDF-" + b"0" * (storage.BUCKET_LIMITS["kyc"]["max_size"] + 1)
        with self.assertRaises(storage.AppError) as ctx:
            await storage.upload_file("kyc", "user-1", _upload(oversized, "documento.pdf"))
        self.assertEqual(ctx.exception.status_code, 413)
        self.assertEqual(ctx.exception.error_code, "FILE_TOO_LARGE")

    async def test_create_signed_url_builds_full_url(self):
        with patch.object(storage.settings, "SUPABASE_URL", "https://proj.supabase.co"), patch.object(
            storage.settings, "SUPABASE_SERVICE_ROLE_KEY", "service-key"
        ), patch("app.services.storage.httpx.AsyncClient") as client_class:
            client_class.return_value.__aenter__.return_value.post = AsyncMock(
                return_value=_fake_response(
                    200, {"signedURL": "/object/sign/kyc/user-1/doc.jpg?token=abc"}
                )
            )
            signed = await storage.create_signed_url("user-1/doc.jpg")

        self.assertEqual(
            signed,
            "https://proj.supabase.co/storage/v1/object/sign/kyc/user-1/doc.jpg?token=abc",
        )

    async def test_sign_many_maps_paths_and_skips_failures(self):
        batch = [
            {"path": "u/a.jpg", "signedURL": "/object/sign/solicitacoes/u/a.jpg?token=1", "error": None},
            {"path": "u/b.jpg", "signedURL": None, "error": "not found"},
        ]
        with patch.object(storage.settings, "SUPABASE_URL", "https://proj.supabase.co"), patch.object(
            storage.settings, "SUPABASE_SERVICE_ROLE_KEY", "service-key"
        ), patch("app.services.storage.httpx.AsyncClient") as client_class:
            client_class.return_value.__aenter__.return_value.post = AsyncMock(
                return_value=_fake_response(200, batch)
            )
            result = await storage.sign_many("solicitacoes", ["u/a.jpg", "u/b.jpg", "u/a.jpg"])

        self.assertEqual(
            result,
            {"u/a.jpg": "https://proj.supabase.co/storage/v1/object/sign/solicitacoes/u/a.jpg?token=1"},
        )

    async def test_sign_many_returns_empty_when_storage_fails(self):
        with patch.object(storage.settings, "SUPABASE_URL", "https://proj.supabase.co"), patch(
            "app.services.storage.httpx.AsyncClient"
        ) as client_class:
            client_class.return_value.__aenter__.return_value.post = AsyncMock(
                return_value=_fake_response(500)
            )
            result = await storage.sign_many("solicitacoes", ["u/a.jpg"])

        self.assertEqual(result, {})


def _fake_response(status_code: int, json_body: dict | None = None):
    class _Resp:
        def __init__(self, status_code, json_body):
            self.status_code = status_code
            self._json_body = json_body or {}
            self.text = json.dumps(self._json_body)

        def json(self):
            return self._json_body

    return _Resp(status_code, json_body)


if __name__ == "__main__":
    unittest.main()
