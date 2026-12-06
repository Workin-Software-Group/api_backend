import importlib.util
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from asyncpg import UniqueViolationError
from sqlalchemy.exc import IntegrityError

from app.routers import certificados, providers, services

_spec = importlib.util.spec_from_file_location(
    "certificados_admin_mod",
    Path(__file__).resolve().parents[1] / "app" / "routers" / "admin" / "certificados.py",
)
admin_certificados = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(admin_certificados)


def _result(value, many=False):
    result = MagicMock()
    result.scalar_one_or_none = lambda: None if many else value
    rows = value if many else []
    result.scalars = lambda: SimpleNamespace(all=lambda: rows)
    return result


def _db(*steps):
    db = AsyncMock()
    db.add = MagicMock()
    queue = [_result(value, many) for value, many in steps]

    async def execute(_stmt):
        return queue.pop(0)

    db.execute = AsyncMock(side_effect=execute)
    return db


def _certificado(**overrides):
    categoria = overrides.pop("categoria", SimpleNamespace(nome="Elétrica"))
    defaults = dict(
        id="cert-1",
        prestador_id="prestador-1",
        categoria_id="cat-1",
        arquivo_url="usuario-1/cert.pdf",
        status="PENDENTE",
        motivo_recusa=None,
        criado_em=None,
        revisado_em=None,
        revisado_por=None,
        categoria=categoria,
        prestador=SimpleNamespace(id="prestador-1", usuario_id="usuario-1"),
    )
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


class AcessoESeloTests(unittest.IsolatedAsyncioTestCase):
    async def test_resposta_do_dono_traz_link_e_a_publica_nao(self):
        certificado = _certificado()
        with patch(
            "app.routers.certificados.storage.create_signed_url",
            AsyncMock(return_value="https://proj.supabase.co/storage/v1/object/sign/kyc/cert.pdf?token=abc"),
        ):
            publico = await certificados.para_resposta(certificado, with_url=False)
            privado = await certificados.para_resposta(certificado, with_url=True)

        self.assertNotIn("arquivo_url", publico)
        self.assertTrue(privado["arquivo_url"].startswith("https://"))

    def test_cliente_so_ve_categoria_aprovada(self):
        prestador = SimpleNamespace(
            certificados=[
                SimpleNamespace(
                    status="APROVADO",
                    categoria_id="cat-1",
                    categoria=SimpleNamespace(nome="Elétrica"),
                ),
                SimpleNamespace(
                    status="RECUSADO",
                    categoria_id="cat-2",
                    categoria=SimpleNamespace(nome="Hidráulica"),
                ),
            ]
        )
        self.assertEqual(
            providers._certificados_aprovados(prestador),
            [{"categoria_id": "cat-1", "categoria": "Elétrica"}],
        )

    def test_selo_do_servico_depende_da_aprovacao(self):
        servico = SimpleNamespace(
            id="s1",
            titulo="Troca",
            descricao=None,
            preco_base=None,
            is_ativo=True,
            categoria_id="cat-1",
            prestador_id="prestador-1",
            criado_em=None,
        )
        self.assertTrue(services._service_to_dict(servico, True)["certificado"])
        self.assertFalse(services._service_to_dict(servico, False)["certificado"])


class EnvioTests(unittest.IsolatedAsyncioTestCase):
    async def test_segundo_pendente_da_mesma_categoria_falha(self):
        prestador = SimpleNamespace(id="prestador-1", categorias=[SimpleNamespace(id="cat-1")])
        db = _db((prestador, False), (_certificado(), False))
        usuario = SimpleNamespace(id="usuario-1", tipo_usuario="PRESTADOR")

        with patch("app.routers.certificados.storage.upload_file", AsyncMock()) as upload:
            response = await certificados.enviar_certificado(
                "cat-1", MagicMock(), current_user=usuario, db=db
            )

        self.assertEqual(response.status_code, 409)
        self.assertEqual(json.loads(response.body)["error"]["code"], "CERTIFICADO_PENDENTE")
        upload.assert_not_awaited()

    async def test_conflito_ao_salvar_remove_arquivo_e_retorna_409(self):
        prestador = SimpleNamespace(id="prestador-1", categorias=[SimpleNamespace(id="cat-1")])
        db = _db((prestador, False), (None, False))
        usuario = SimpleNamespace(id="usuario-1", tipo_usuario="PRESTADOR")
        violacao = UniqueViolationError()
        violacao.constraint_name = "uq_certificados_pendente"
        erro_driver = Exception()
        erro_driver.__cause__ = violacao
        db.commit.side_effect = IntegrityError(None, None, erro_driver)
        caminho = "usuario-1/cert.pdf"

        with (
            patch.object(certificados.storage, "upload_file", AsyncMock(return_value=caminho)),
            patch.object(certificados.storage, "delete_file", AsyncMock()) as remover,
        ):
            resposta = await certificados.enviar_certificado(
                "cat-1", MagicMock(), current_user=usuario, db=db
            )

        self.assertEqual(resposta.status_code, 409)
        self.assertEqual(json.loads(resposta.body)["error"]["code"], "CERTIFICADO_PENDENTE")
        db.rollback.assert_awaited_once()
        remover.assert_awaited_once_with("kyc", caminho)

    async def test_categoria_fora_do_perfil_falha_sem_upload(self):
        prestador = SimpleNamespace(id="prestador-1", categorias=[SimpleNamespace(id="outra")])
        db = _db((prestador, False))
        usuario = SimpleNamespace(id="usuario-1", tipo_usuario="PRESTADOR")

        with patch("app.routers.certificados.storage.upload_file", AsyncMock()) as upload:
            response = await certificados.enviar_certificado(
                "cat-1", MagicMock(), current_user=usuario, db=db
            )

        self.assertEqual(response.status_code, 400)
        upload.assert_not_awaited()


class DecisaoAdminTests(unittest.IsolatedAsyncioTestCase):
    async def test_aprovar_expoe_selo_e_avisa_o_prestador(self):
        anterior = SimpleNamespace(id="cert-antigo", status="APROVADO")
        certificado = _certificado()
        db = _db((certificado, False), ([anterior], True))
        admin = SimpleNamespace(id="admin-1")

        with patch.object(admin_certificados, "notify") as notify:
            response = await admin_certificados.aprovar_certificado("cert-1", admin=admin, db=db)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(certificado.status, "APROVADO")
        self.assertEqual(anterior.status, "SUBSTITUIDO")
        self.assertEqual(notify.call_args.kwargs["tipo"], "CERTIFICADO_APROVADO")
        self.assertEqual(notify.call_args.args[4], "certificado")

    async def test_recusar_nao_expoe_selo(self):
        certificado = _certificado()
        db = _db((certificado, False))
        admin = SimpleNamespace(id="admin-1")
        motivo = SimpleNamespace(motivo=" Documento ilegível ")

        with patch.object(admin_certificados, "notify") as notify:
            response = await admin_certificados.recusar_certificado(
                "cert-1", motivo, admin=admin, db=db
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(certificado.status, "RECUSADO")
        self.assertNotEqual(certificado.status, "APROVADO")
        self.assertEqual(certificado.motivo_recusa, "Documento ilegível")
        self.assertEqual(notify.call_args.kwargs["tipo"], "CERTIFICADO_RECUSADO")
        self.assertIn("Documento ilegível", notify.call_args.args[3])

    async def test_recusar_com_motivo_em_branco_falha_antes_de_consultar_banco(self):
        db = _db()
        admin = SimpleNamespace(id="admin-1")
        motivo = SimpleNamespace(motivo="   ")

        resposta = await admin_certificados.recusar_certificado("cert-1", motivo, admin=admin, db=db)

        self.assertEqual(resposta.status_code, 400)
        self.assertEqual(json.loads(resposta.body)["error"]["field"], "motivo")
        db.execute.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
