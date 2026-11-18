from typing import Any, Optional
from fastapi import HTTPException
from fastapi.responses import JSONResponse


def success_response(data: Any, meta: Optional[dict] = None, status_code: int = 200):
    content = {"data": data}
    if meta:
        content["meta"] = meta
    return JSONResponse(content=content, status_code=status_code)


def error_response(code: str, message: str, field: Optional[str] = None, status_code: int = 400):
    error = {"code": code, "message": message}
    if field:
        error["field"] = field
    return JSONResponse(content={"error": error}, status_code=status_code)


def kyc_pendente(user, acao: str):
    """Resposta 403 KYC_REQUIRED se o usuário ainda não foi verificado; None se liberado."""
    if user.is_verificado:
        return None
    return error_response(
        "KYC_REQUIRED",
        f"É necessário concluir a verificação de identidade (KYC) para {acao}",
        status_code=403,
    )


class AppError(HTTPException):
    def __init__(self, status_code: int, code: str, message: str, field: str = None):
        self.error_code = code
        self.error_message = message
        self.error_field = field
        super().__init__(
            status_code=status_code,
            detail={"code": code, "message": message, "field": field},
        )
