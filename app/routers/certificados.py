from fastapi import APIRouter, Depends, File, Form, UploadFile
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.core.responses import AppError, error_response, success_response
from app.models.models import Certificado, Prestador, Usuario
from app.services import storage

router = APIRouter()


def marcar_substituido(anteriores, novo_id: str) -> None:
    for antigo in anteriores:
        if antigo.id != novo_id and antigo.status == "APROVADO":
            antigo.status = "SUBSTITUIDO"


def _nome_categoria(certificado: Certificado) -> str | None:
    categoria = certificado.categoria
    nome = categoria.nome.strip() if categoria and categoria.nome else None
    return nome or None


async def _url_assinada(path: str | None) -> str | None:
    if not path or storage.is_legacy_mock_url(path):
        return None
    try:
        return await storage.create_signed_url(path)
    except AppError:
        return None


async def para_resposta(certificado: Certificado, *, with_url: bool) -> dict:
    data = {
        "id": certificado.id,
        "prestador_id": certificado.prestador_id,
        "categoria_id": certificado.categoria_id,
        "categoria": _nome_categoria(certificado),
        "status": certificado.status,
        "motivo_recusa": certificado.motivo_recusa,
        "criado_em": certificado.criado_em.isoformat() if certificado.criado_em else None,
    }
    if with_url:
        data["arquivo_url"] = await _url_assinada(certificado.arquivo_url)
    return data


def _opcoes():
    return (selectinload(Certificado.categoria),)


def _erro_certificado_pendente():
    return error_response(
        "CERTIFICADO_PENDENTE",
        "Já existe um certificado em análise para esta categoria",
        status_code=409,
    )


@router.get("/me")
async def listar_meus_certificados(
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if current_user.tipo_usuario not in ("PRESTADOR", "AMBOS"):
        return error_response("FORBIDDEN", "Apenas prestadores enviam certificado", status_code=403)

    prestador = (
        await db.execute(select(Prestador).where(Prestador.usuario_id == current_user.id))
    ).scalar_one_or_none()
    if not prestador:
        return error_response("NOT_FOUND", "Perfil de prestador não encontrado", status_code=404)

    itens = (
        await db.execute(
            select(Certificado)
            .where(
                Certificado.prestador_id == prestador.id,
                Certificado.status != "SUBSTITUIDO",
            )
            .options(*_opcoes())
            .order_by(Certificado.criado_em.desc())
        )
    ).scalars().all()
    return success_response([await para_resposta(item, with_url=True) for item in itens])


@router.post("", status_code=201)
async def enviar_certificado(
    categoria_id: str = Form(...),
    file: UploadFile = File(...),
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if current_user.tipo_usuario not in ("PRESTADOR", "AMBOS"):
        return error_response("FORBIDDEN", "Apenas prestadores enviam certificado", status_code=403)

    categoria_id = categoria_id.strip()
    if not categoria_id:
        return error_response("CATEGORIA_INVALIDA", "Escolha uma categoria do seu perfil", field="categoria_id")

    prestador = (
        await db.execute(
            select(Prestador)
            .where(Prestador.usuario_id == current_user.id)
            .options(selectinload(Prestador.categorias))
        )
    ).scalar_one_or_none()
    if not prestador:
        return error_response("NOT_FOUND", "Perfil de prestador não encontrado", status_code=404)
    if not any(categoria.id == categoria_id for categoria in prestador.categorias):
        return error_response(
            "CATEGORIA_INVALIDA",
            "Escolha uma categoria do seu perfil",
            field="categoria_id",
        )

    pendente = (
        await db.execute(
            select(Certificado).where(
                Certificado.prestador_id == prestador.id,
                Certificado.categoria_id == categoria_id,
                Certificado.status == "PENDENTE",
            )
        )
    ).scalar_one_or_none()
    if pendente:
        return _erro_certificado_pendente()

    caminho = await storage.upload_file("kyc", current_user.id, file)
    certificado = Certificado(
        prestador_id=prestador.id,
        categoria_id=categoria_id,
        arquivo_url=caminho,
        status="PENDENTE",
    )
    db.add(certificado)
    try:
        await db.commit()
    except IntegrityError as erro:
        await db.rollback()
        await storage.delete_file("kyc", caminho)
        if getattr(erro.orig.__cause__, "constraint_name", None) == "uq_certificados_pendente":
            return _erro_certificado_pendente()
        raise

    salvo = (
        await db.execute(
            select(Certificado).where(Certificado.id == certificado.id).options(*_opcoes())
        )
    ).scalar_one()
    return success_response(await para_resposta(salvo, with_url=True), status_code=201)
