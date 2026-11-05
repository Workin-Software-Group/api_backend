"""Chave Pix de recebimento: valida e normaliza a chave e o documento do titular."""
import re
import uuid

from email_validator import EmailNotValidError, validate_email

from app.core.responses import AppError
from app.core.validators import cnpj_valido, cpf_valido


def _digits(value: str) -> str:
    return re.sub(r"\D", "", value or "")


def normalize_document(cpf_cnpj: str) -> str:
    documento = _digits(cpf_cnpj)
    if not (cpf_valido(documento) or cnpj_valido(documento)):
        raise AppError(422, "INVALID_DOCUMENT", "CPF ou CNPJ do titular inválido", "cpf_cnpj")
    return documento


def normalize_key(tipo: str, chave: str) -> str:
    """Devolve a chave no formato padrão do Pix ou recusa se ela for inválida para o tipo."""
    chave = (chave or "").strip()
    if tipo == "CPF" and cpf_valido(_digits(chave)):
        return _digits(chave)
    if tipo == "CNPJ" and cnpj_valido(_digits(chave)):
        return _digits(chave)
    if tipo == "EMAIL":
        try:
            return validate_email(chave, check_deliverability=False).normalized.lower()
        except EmailNotValidError:
            pass
    if tipo == "CELULAR":
        numero = _digits(chave)
        if len(numero) == 13 and numero.startswith("55"):
            numero = numero[2:]
        if len(numero) == 11 and numero[2] == "9":
            return f"+55{numero}"
    if tipo == "ALEATORIA":
        try:
            return str(uuid.UUID(chave))
        except ValueError:
            pass
    raise AppError(422, "INVALID_PIX_KEY", "Chave Pix inválida para o tipo escolhido", "chave")


def mask_key(tipo: str, chave: str) -> str:
    """Versão da chave para exibir em tela: identifica sem mostrar o dado inteiro."""
    if tipo == "CPF":
        return f"***.{chave[3:6]}.{chave[6:9]}-**"
    if tipo == "CNPJ":
        return f"**.{chave[2:5]}.{chave[5:8]}/****-**"
    if tipo == "EMAIL":
        usuario, _, dominio = chave.partition("@")
        return f"{usuario[:2]}***@{dominio}"
    if tipo == "CELULAR":
        return f"(**) *****-{chave[-4:]}"
    return f"{chave[:4]}...{chave[-4:]}"
