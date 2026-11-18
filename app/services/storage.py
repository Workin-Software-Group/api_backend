"""Upload/download de arquivos no Supabase Storage.

Buckets físicos: `portfolio`, `kyc` e `solicitacoes`. A foto de perfil usa as
regras `perfil` e é gravada no bucket público `portfolio`.
"""
import logging
import uuid
from typing import Optional

import httpx
from fastapi import UploadFile

from app.core.config import settings
from app.core.responses import AppError

logger = logging.getLogger(__name__)

BUCKET_LIMITS = {
    "kyc": {
        "max_size": 10 * 1024 * 1024,
        "allowed_types": {"image/jpeg", "image/png", "image/webp", "application/pdf"},
    },
    "portfolio": {
        "max_size": 50 * 1024 * 1024,
        "allowed_types": {"image/jpeg", "image/png", "image/webp", "video/mp4", "video/webm"},
    },
    "solicitacoes": {
        "max_size": 10 * 1024 * 1024,
        "allowed_types": {"image/jpeg", "image/png", "image/webp"},
    },
    "perfil": {
        "max_size": 5 * 1024 * 1024,
        "allowed_types": {"image/jpeg", "image/png", "image/webp"},
    },
}

# A foto de perfil precisa de URL pública. O bucket `portfolio` já é público;
# não há bucket próprio de avatar no Storage.
_STORAGE_BUCKET = {
    "perfil": "portfolio",
}

EXTENSION_BY_MIME = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "application/pdf": ".pdf",
    "video/mp4": ".mp4",
    "video/webm": ".webm",
}

_CHUNK_SIZE = 1024 * 1024
_HEADER_SIZE = 32


def _detect_mime(header: bytes) -> Optional[str]:
    if header[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if header[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if header[:5] == b"%PDF-":
        return "application/pdf"
    if header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return "image/webp"
    if header[4:8] == b"ftyp":
        return "video/mp4"
    if header[:4] == b"\x1a\x45\xdf\xa3":
        return "video/webm"
    return None


def is_legacy_mock_url(value: Optional[str]) -> bool:
    """Detecta URLs do antigo upload mock (nunca existiram em disco)."""
    return bool(value) and value.startswith("http") and "/uploads/" in value


def _headers(content_type: Optional[str] = None) -> dict:
    headers = {
        "Authorization": f"Bearer {settings.SUPABASE_SERVICE_ROLE_KEY}",
        "apikey": settings.SUPABASE_SERVICE_ROLE_KEY,
    }
    if content_type:
        headers["Content-Type"] = content_type
    return headers


async def _read_and_validate(file: UploadFile, bucket: str) -> tuple[bytes, str, str]:
    limits = BUCKET_LIMITS[bucket]
    header = b""
    chunks = []
    total = 0

    while True:
        chunk = await file.read(_CHUNK_SIZE)
        if not chunk:
            break
        total += len(chunk)
        if total > limits["max_size"]:
            raise AppError(
                413,
                "FILE_TOO_LARGE",
                f"Arquivo excede o limite de {limits['max_size'] // (1024 * 1024)}MB",
            )
        if len(header) < _HEADER_SIZE:
            header += chunk[: _HEADER_SIZE - len(header)]
        chunks.append(chunk)

    if total == 0:
        raise AppError(400, "EMPTY_FILE", "Arquivo vazio")

    mime = _detect_mime(header)
    if mime is None or mime not in limits["allowed_types"]:
        raise AppError(400, "INVALID_FILE_TYPE", "Tipo de arquivo não permitido ou conteúdo inválido")

    return b"".join(chunks), mime, EXTENSION_BY_MIME[mime]


async def upload_file(bucket: str, user_id: str, file: UploadFile) -> str:
    """Valida e envia o arquivo para o bucket, retornando o caminho salvo."""
    content, mime, ext = await _read_and_validate(file, bucket)
    destino = _STORAGE_BUCKET.get(bucket, bucket)
    path = f"{user_id}/{uuid.uuid4()}{ext}"
    url = f"{settings.SUPABASE_URL}/storage/v1/object/{destino}/{path}"

    async with httpx.AsyncClient(timeout=30.0) as client:
        try:
            resp = await client.post(url, headers=_headers(mime), content=content)
        except httpx.HTTPError as exc:
            logger.error("Falha de rede ao enviar para o Supabase Storage (bucket=%s): %r", destino, exc)
            raise AppError(502, "STORAGE_UNAVAILABLE", "Falha ao enviar arquivo, tente novamente")

    if resp.status_code not in (200, 201):
        logger.error(
            "Supabase Storage recusou o upload (bucket=%s, status=%s): %s",
            destino, resp.status_code, resp.text,
        )
        raise AppError(502, "STORAGE_UPLOAD_FAILED", "Falha ao salvar arquivo")

    return path


_PUBLIC_PREFIX = "/storage/v1/object/public/portfolio/"


def to_path(value: str) -> str:
    """Aceita caminho ou URL pública do bucket e devolve só o caminho."""
    return value.split(_PUBLIC_PREFIX, 1)[1] if _PUBLIC_PREFIX in value else value


def is_external_url(value: Optional[str]) -> bool:
    """URL absoluta que não aponta para o bucket de portfólio (ex.: imagens de seed)."""
    return bool(value) and value.startswith("http") and _PUBLIC_PREFIX not in value


def is_owned_path(path: str, user_id: str) -> bool:
    """O caminho precisa estar na pasta do usuário e sem tentativa de travessia."""
    return path.startswith(f"{user_id}/") and ".." not in path


def get_public_url(path: str) -> str:
    if is_external_url(path):
        return path
    return f"{settings.SUPABASE_URL}{_PUBLIC_PREFIX}{to_path(path)}"


async def create_signed_url(path: str, expires_in: int = 300) -> str:
    url = f"{settings.SUPABASE_URL}/storage/v1/object/sign/kyc/{path}"

    async with httpx.AsyncClient(timeout=15.0) as client:
        try:
            resp = await client.post(url, headers=_headers("application/json"), json={"expiresIn": expires_in})
        except httpx.HTTPError as exc:
            logger.error("Falha de rede ao gerar signed URL (path=%s): %r", path, exc)
            raise AppError(502, "STORAGE_UNAVAILABLE", "Falha ao gerar link de acesso")

    if resp.status_code != 200:
        logger.error("Supabase Storage recusou o signed URL (path=%s, status=%s): %s", path, resp.status_code, resp.text)
        raise AppError(502, "STORAGE_SIGN_FAILED", "Falha ao gerar link de acesso")

    signed_path = resp.json().get("signedURL")
    if not signed_path:
        raise AppError(502, "STORAGE_SIGN_FAILED", "Falha ao gerar link de acesso")

    return _absolute_signed_url(signed_path)


def _absolute_signed_url(signed_path: str) -> str:
    """A API devolve `/object/sign/...`; o link só funciona sob `/storage/v1`."""
    if not signed_path.startswith("/storage/v1"):
        signed_path = f"/storage/v1{signed_path}"
    return f"{settings.SUPABASE_URL}{signed_path}"


async def sign_many(bucket: str, paths: list[str], expires_in: int = 3600) -> dict[str, str]:
    """Assina vários caminhos de um bucket privado em uma chamada.

    Best-effort: se o Storage falhar, devolve só o que conseguiu assinar, para a
    listagem não quebrar por causa das fotos.
    """
    unicos = list(dict.fromkeys(paths))
    if not unicos:
        return {}
    url = f"{settings.SUPABASE_URL}/storage/v1/object/sign/{bucket}"

    async with httpx.AsyncClient(timeout=15.0) as client:
        try:
            resp = await client.post(
                url, headers=_headers("application/json"), json={"expiresIn": expires_in, "paths": unicos}
            )
        except httpx.HTTPError as exc:
            logger.error("Falha de rede ao assinar URLs (bucket=%s): %r", bucket, exc)
            return {}

    if resp.status_code != 200:
        logger.error("Supabase Storage recusou a assinatura em lote (bucket=%s, status=%s): %s", bucket, resp.status_code, resp.text)
        return {}

    return {
        item["path"]: _absolute_signed_url(item["signedURL"])
        for item in resp.json()
        if item.get("signedURL") and item.get("path")
    }


async def delete_file(bucket: str, path: Optional[str]) -> None:
    """Remoção best-effort: falha aqui não deve travar a operação principal."""
    if not path or is_legacy_mock_url(path) or is_external_url(path):
        return
    url = f"{settings.SUPABASE_URL}/storage/v1/object/{bucket}/{to_path(path)}"
    async with httpx.AsyncClient(timeout=15.0) as client:
        try:
            await client.delete(url, headers=_headers())
        except httpx.HTTPError as exc:
            logger.warning("Falha ao deletar arquivo do Supabase Storage (bucket=%s, path=%s): %r", bucket, path, exc)
