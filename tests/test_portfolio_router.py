import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.routers import portfolio


def _midia(**overrides):
    defaults = dict(
        id="midia-1",
        tipo="FOTO",
        url="prestador-1/abc123.jpg",
        descricao="Serviço concluído",
        criado_em=None,
    )
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


class MidiaToDictTests(unittest.TestCase):
    def test_builds_public_url_for_real_path(self):
        with patch.object(portfolio.storage.settings, "SUPABASE_URL", "https://proj.supabase.co"):
            result = portfolio._midia_to_dict(_midia())

        self.assertEqual(
            result["url"], "https://proj.supabase.co/storage/v1/object/public/portfolio/prestador-1/abc123.jpg"
        )
        self.assertFalse(result["reenvio_necessario"])

    def test_external_seed_url_is_returned_untouched(self):
        url = "https://images.unsplash.com/photo-1503387762-592deb58ef4e?w=800&q=80"

        result = portfolio._midia_to_dict(_midia(url=url))

        self.assertEqual(result["url"], url)
        self.assertFalse(result["reenvio_necessario"])

    def test_owned_path_check(self):
        self.assertTrue(portfolio.storage.is_owned_path("user-1/a.jpg", "user-1"))
        self.assertFalse(portfolio.storage.is_owned_path("user-2/a.jpg", "user-1"))
        self.assertFalse(portfolio.storage.is_owned_path("user-1/../user-2/a.jpg", "user-1"))
        self.assertFalse(portfolio.storage.is_owned_path("https://evil.com/a.jpg", "user-1"))

    def test_legacy_mock_url_resolves_to_null_with_flag(self):
        midia = _midia(url="https://api.appworkin.com.br/uploads/prestador-1/file-1")

        result = portfolio._midia_to_dict(midia)

        self.assertIsNone(result["url"])
        self.assertTrue(result["reenvio_necessario"])


if __name__ == "__main__":
    unittest.main()
