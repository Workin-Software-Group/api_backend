"""
Serviço de envio de e-mail via Resend (https://resend.com)
Gratuito até 3.000 e-mails/mês — ideal para início.

Alternativas compatíveis (mesma API REST):
  - SendGrid: troque a URL e o header de autenticação
  - Mailgun: idem
"""
import httpx
from app.core.config import settings
import logging

logger = logging.getLogger(__name__)


async def send_email(to: str, subject: str, html: str) -> bool:
    """
    Envia e-mail via Resend API.
    Retorna True se enviado com sucesso, False caso contrário.
    Em dev (RESEND_API_KEY vazio), apenas loga o e-mail no terminal.
    """
    if not settings.RESEND_API_KEY:
        # Modo dev: exibe no terminal em vez de enviar
        logger.warning(
            f"\n{'='*60}\n"
            f"[DEV] E-mail NÃO enviado (RESEND_API_KEY não configurado)\n"
            f"Para: {to}\n"
            f"Assunto: {subject}\n"
            f"{'='*60}"
        )
        return True

    try:
        async with httpx.AsyncClient() as client:
            response = await client.post(
                "https://api.resend.com/emails",
                headers={
                    "Authorization": f"Bearer {settings.RESEND_API_KEY}",
                    "Content-Type": "application/json",
                },
                json={
                    "from": settings.EMAIL_FROM,
                    "to": [to],
                    "subject": subject,
                    "html": html,
                },
                timeout=10.0,
            )
            response.raise_for_status()
            return True
    except Exception as e:
        logger.error(f"Erro ao enviar e-mail para {to}: {e}")
        return False


async def send_reset_password_email(to: str, token: str) -> bool:
    reset_url = f"{settings.APP_URL}/reset-password?token={token}"

    html = f"""
    <div style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto;">
        <h2 style="color: #1a1a2e;">Redefinição de Senha — Workin</h2>
        <p>Recebemos uma solicitação para redefinir a senha da sua conta.</p>
        <p>Clique no botão abaixo para criar uma nova senha. O link expira em <strong>1 hora</strong>.</p>
        <div style="text-align: center; margin: 32px 0;">
            <a href="{reset_url}"
               style="background-color: #6c63ff; color: white; padding: 14px 28px;
                      text-decoration: none; border-radius: 8px; font-size: 16px;">
                Redefinir minha senha
            </a>
        </div>
        <p style="color: #666; font-size: 13px;">
            Se você não solicitou a redefinição, ignore este e-mail.
            Sua senha permanece a mesma.
        </p>
        <p style="color: #666; font-size: 13px;">
            Ou copie e cole este link no navegador:<br>
            <a href="{reset_url}">{reset_url}</a>
        </p>
        <hr style="border: none; border-top: 1px solid #eee; margin: 24px 0;">
        <p style="color: #999; font-size: 12px;">Workin — Marketplace de Serviços</p>
    </div>
    """

    return await send_email(
        to=to,
        subject="Redefinição de senha — Workin",
        html=html,
    )
