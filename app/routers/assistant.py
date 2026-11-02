from typing import Any

import httpx
from fastapi import APIRouter, Depends

from app.core.config import settings
from app.core.dependencies import get_current_user
from app.core.responses import error_response, success_response
from app.models.models import Usuario
from app.schemas.assistant import AssistantChatRequest, AssistantRequestDraftRequest

router = APIRouter()


def _searchia_url(path: str) -> str:
    return f"{settings.SEARCHIA_BASE_URL.rstrip('/')}/{path.lstrip('/')}"


def _upstream_error_message(data: Any) -> str:
    if isinstance(data, dict):
        detail = data.get("detail")
        if isinstance(detail, str) and detail:
            return detail

        error = data.get("error")
        if isinstance(error, dict) and error.get("message"):
            return str(error["message"])
        if isinstance(error, str) and error:
            return error

    return "O servico de IA nao conseguiu processar a solicitacao"


async def _post_to_searchia(path: str, payload: dict[str, Any]):
    try:
        async with httpx.AsyncClient(timeout=settings.SEARCHIA_TIMEOUT_SECONDS) as client:
            response = await client.post(_searchia_url(path), json=payload)
    except httpx.TimeoutException:
        return error_response(
            "SEARCHIA_TIMEOUT",
            "O servico de IA demorou demais para responder",
            status_code=504,
        )
    except httpx.RequestError:
        return error_response(
            "SEARCHIA_UNAVAILABLE",
            "O servico de IA esta indisponivel",
            status_code=502,
        )

    try:
        data = response.json()
    except ValueError:
        return error_response(
            "INVALID_SEARCHIA_RESPONSE",
            "O servico de IA retornou uma resposta invalida",
            status_code=502,
        )

    if response.is_error:
        status_code = response.status_code if response.status_code < 500 else 502
        return error_response(
            "SEARCHIA_ERROR",
            _upstream_error_message(data),
            status_code=status_code,
        )

    return success_response(data)


def _validate_session_owner(session_id: str, current_user: Usuario):
    expected_prefix = f"user-{current_user.id}-"
    if not session_id.startswith(expected_prefix):
        return error_response(
            "INVALID_SESSION",
            "A sessao de IA nao pertence ao usuario autenticado",
            status_code=403,
        )
    return None


@router.post("/chat")
async def chat(
    body: AssistantChatRequest,
    current_user: Usuario = Depends(get_current_user),
):
    session_error = _validate_session_owner(body.session_id, current_user)
    if session_error:
        return session_error
    return await _post_to_searchia("/chat/", body.model_dump(exclude_none=True))


@router.post("/search/providers")
async def search_providers(
    body: AssistantChatRequest,
    current_user: Usuario = Depends(get_current_user),
):
    session_error = _validate_session_owner(body.session_id, current_user)
    if session_error:
        return session_error
    return await _post_to_searchia(
        "/search/providers", body.model_dump(exclude_none=True)
    )


@router.post("/request-drafts")
async def request_draft(
    body: AssistantRequestDraftRequest,
    _current_user: Usuario = Depends(get_current_user),
):
    return await _post_to_searchia("/chat/request-drafts", body.model_dump())
