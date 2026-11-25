import unittest
from unittest.mock import patch

from app.routers.providers import CapaInvalida, normalizar_foto_capa, url_foto_capa
from app.services import storage


class FotoCapaTests(unittest.TestCase):
    def test_vazio_remove_a_capa(self):
        self.assertIsNone(normalizar_foto_capa(None, "user-1"))
        self.assertIsNone(normalizar_foto_capa("   ", "user-1"))

    def test_aceita_caminho_do_proprio_usuario(self):
        self.assertEqual(
            normalizar_foto_capa("user-1/abc.jpg", "user-1"),
            "user-1/abc.jpg",
        )

    def test_aceita_url_publica_do_bucket(self):
        url = (
            "https://proj.supabase.co/storage/v1/object/public/"
            "portfolio/user-1/abc.jpg"
        )
        self.assertEqual(normalizar_foto_capa(url, "user-1"), "user-1/abc.jpg")

    def test_rejeita_arquivo_de_outro_usuario_ou_url_externa(self):
        with self.assertRaises(CapaInvalida):
            normalizar_foto_capa("user-2/abc.jpg", "user-1")
        with self.assertRaises(CapaInvalida):
            normalizar_foto_capa("user-1/../user-2/abc.jpg", "user-1")
        with self.assertRaises(CapaInvalida):
            normalizar_foto_capa("https://evil.example/a.jpg", "user-1")

    def test_resposta_devolve_url_publica_e_ignora_upload_antigo(self):
        with patch.object(storage.settings, "SUPABASE_URL", "https://proj.supabase.co"):
            self.assertEqual(
                url_foto_capa("user-1/abc.jpg"),
                "https://proj.supabase.co/storage/v1/object/public/"
                "portfolio/user-1/abc.jpg",
            )
        self.assertIsNone(url_foto_capa(None))
        self.assertIsNone(
            url_foto_capa("https://api.appworkin.com.br/uploads/user-1/file-1")
        )


if __name__ == "__main__":
    unittest.main()
