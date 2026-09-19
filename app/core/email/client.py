"""
Cliente fino sobre o SDK da Resend.
Roda a chamada (síncrona) em thread e faz um retry simples em falhas transitórias.
"""
import asyncio
import logging

import resend

from app.core.config import settings

logger = logging.getLogger(__name__)

resend.api_key = settings.RESEND_API_KEY

_MAX_ATTEMPTS = 2
_RETRY_DELAY_SECONDS = 2


def _send_sync(to: str, subject: str, html: str) -> None:
    resend.Emails.send(
        {
            "from": f"{settings.EMAIL_FROM_NAME} <{settings.EMAIL_FROM}>",
            "to": [to],
            "subject": subject,
            "html": html,
        }
    )


async def send(to: str, subject: str, html: str) -> bool:
    if not settings.RESEND_API_KEY:
        logger.warning(
            f"\n{'='*60}\n"
            f"[DEV] E-mail não enviado — RESEND_API_KEY não configurada\n"
            f"Para: {to} | Assunto: {subject}\n"
            f"{'='*60}"
        )
        return True

    for attempt in range(1, _MAX_ATTEMPTS + 1):
        try:
            await asyncio.to_thread(_send_sync, to, subject, html)
            logger.info(f"[Email] Enviado para {to} (assunto: {subject})")
            return True
        except Exception as e:
            is_last_attempt = attempt == _MAX_ATTEMPTS
            logger.error(
                f"[Email] Falha ao enviar para {to} (tentativa {attempt}/{_MAX_ATTEMPTS}): {e}"
            )
            if not is_last_attempt:
                await asyncio.sleep(_RETRY_DELAY_SECONDS)

    return False
