import unittest

from app.core.responses import AppError
from app.core.validators import cnpj_valido
from app.services.pix_keys import mask_key, normalize_document, normalize_key

CPF = "52998224725"
CNPJ = "11222333000181"


class NormalizeKeyTests(unittest.TestCase):
    def test_accepts_each_key_type_in_any_common_format(self):
        self.assertEqual(normalize_key("CPF", "529.982.247-25"), CPF)
        self.assertEqual(normalize_key("CNPJ", "11.222.333/0001-81"), CNPJ)
        self.assertEqual(normalize_key("EMAIL", " Ana@Example.COM "), "ana@example.com")
        self.assertEqual(normalize_key("CELULAR", "(11) 98765-4321"), "+5511987654321")
        self.assertEqual(normalize_key("CELULAR", "+55 11 98765-4321"), "+5511987654321")
        aleatoria = "123e4567-e89b-12d3-a456-426614174000"
        self.assertEqual(normalize_key("ALEATORIA", aleatoria.upper()), aleatoria)

    def test_rejects_invalid_keys(self):
        casos = [
            ("CPF", "111.111.111-11"), ("CPF", "123"), ("CNPJ", "11222333000180"),
            ("EMAIL", "sem-arroba"), ("CELULAR", "1133334444"), ("ALEATORIA", "nao-e-uuid"),
            ("CPF", CNPJ),
        ]
        for tipo, chave in casos:
            with self.assertRaises(AppError, msg=f"{tipo} {chave}"):
                normalize_key(tipo, chave)

    def test_document_accepts_cpf_or_cnpj_only(self):
        self.assertEqual(normalize_document("529.982.247-25"), CPF)
        self.assertEqual(normalize_document("11.222.333/0001-81"), CNPJ)
        with self.assertRaises(AppError):
            normalize_document("12345678900")

    def test_cnpj_check_digits(self):
        self.assertTrue(cnpj_valido(CNPJ))
        self.assertFalse(cnpj_valido("11222333000182"))
        self.assertFalse(cnpj_valido("11111111111111"))


class MaskKeyTests(unittest.TestCase):
    def test_never_shows_the_whole_key(self):
        self.assertEqual(mask_key("CPF", CPF), "***.982.247-**")
        self.assertEqual(mask_key("CNPJ", CNPJ), "**.222.333/****-**")
        self.assertEqual(mask_key("EMAIL", "ana.souza@example.com"), "an***@example.com")
        self.assertEqual(mask_key("CELULAR", "+5511987654321"), "(**) *****-4321")
        self.assertEqual(mask_key("ALEATORIA", "123e4567-e89b-12d3-a456-426614174000"), "123e...4000")


if __name__ == "__main__":
    unittest.main()
