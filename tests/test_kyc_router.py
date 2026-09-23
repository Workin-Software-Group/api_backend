import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from app.routers import kyc


def _verificacao(**overrides):
    defaults = dict(
        id="kyc-1",
        usuario_id="usuario-dono",
        status="PENDENTE",
        documento_url="usuario-dono/doc.jpg",
        selfie_url="usuario-dono/selfie.jpg",
        motivo_recusa=None,
        criado_em=None,
    )
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def _db_returning(verificacao):
    db = AsyncMock()
    db.add = MagicMock()
    result = AsyncMock()
    result.scalar_one_or_none = lambda: verificacao
    db.execute = AsyncMock(return_value=result)
    return db


class KycDetailAccessTests(unittest.IsolatedAsyncioTestCase):
    async def test_other_user_cannot_view_kyc(self):
        verificacao = _verificacao()
        db = _db_returning(verificacao)
        outro_usuario = SimpleNamespace(id="outro-usuario", is_admin=False)

        response = await kyc.get_kyc_detail("kyc-1", current_user=outro_usuario, db=db)

        self.assertEqual(response.status_code, 403)
        self.assertEqual(json.loads(response.body)["error"]["code"], "FORBIDDEN")

    async def test_owner_can_view_own_kyc(self):
        verificacao = _verificacao()
        db = _db_returning(verificacao)
        dono = SimpleNamespace(id="usuario-dono", is_admin=False)

        with patch(
            "app.routers.kyc.storage.create_signed_url",
            AsyncMock(return_value="https://proj.supabase.co/storage/v1/object/sign/kyc/x?token=abc"),
        ):
            response = await kyc.get_kyc_detail("kyc-1", current_user=dono, db=db)

        self.assertEqual(response.status_code, 200)
        body = json.loads(response.body)["data"]
        self.assertTrue(body["documento_url"].startswith("https://"))

    async def test_admin_can_view_and_logs_action(self):
        verificacao = _verificacao()
        db = _db_returning(verificacao)
        admin = SimpleNamespace(id="admin-1", is_admin=True)

        with patch(
            "app.routers.kyc.storage.create_signed_url",
            AsyncMock(return_value="https://proj.supabase.co/storage/v1/object/sign/kyc/x?token=abc"),
        ):
            response = await kyc.get_kyc_detail("kyc-1", current_user=admin, db=db)

        self.assertEqual(response.status_code, 200)
        db.add.assert_called_once()
        db.commit.assert_awaited()


class LegacyKycRecordTests(unittest.IsolatedAsyncioTestCase):
    async def test_legacy_mock_url_resolves_to_null_with_flag(self):
        verificacao = _verificacao(
            documento_url="https://api.appworkin.com.br/uploads/usuario-dono/file-1",
            selfie_url="usuario-dono/selfie.jpg",
        )

        with patch(
            "app.routers.kyc.storage.create_signed_url",
            AsyncMock(return_value="https://proj.supabase.co/storage/v1/object/sign/kyc/selfie.jpg?token=abc"),
        ):
            result = await kyc._kyc_to_dict(verificacao)

        self.assertIsNone(result["documento_url"])
        self.assertTrue(result["reenvio_necessario"])
        self.assertEqual(
            result["selfie_url"], "https://proj.supabase.co/storage/v1/object/sign/kyc/selfie.jpg?token=abc"
        )


if __name__ == "__main__":
    unittest.main()
