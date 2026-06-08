"""
Serviço de envio de e-mail via Gmail SMTP.
Funciona para qualquer destinatário sem necessidade de verificar domínio.
"""
import asyncio
import smtplib
import logging
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from app.core.config import settings

logger = logging.getLogger(__name__)


def _smtp_send_sync(to: str, subject: str, html: str) -> None:
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = f"Workin <{settings.SMTP_USER}>"
    msg["To"] = to
    msg.attach(MIMEText(html, "html", "utf-8"))

    with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=15) as server:
        server.ehlo()
        server.starttls()
        server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
        server.sendmail(settings.SMTP_USER, [to], msg.as_string())


async def send_email(to: str, subject: str, html: str) -> bool:
    if not settings.SMTP_USER or not settings.SMTP_PASSWORD:
        logger.warning(
            f"\n{'='*60}\n"
            f"[DEV] E-mail não enviado — SMTP_USER/SMTP_PASSWORD não configurados\n"
            f"Para: {to} | Assunto: {subject}\n"
            f"{'='*60}"
        )
        return True

    try:
        await asyncio.to_thread(_smtp_send_sync, to, subject, html)
        logger.info(f"[Email] Enviado para {to}")
        return True
    except Exception as e:
        logger.error(f"[Email] Falha ao enviar para {to}: {e}")
        return False


async def send_reset_password_email(to: str, codigo: str) -> bool:
    digits = "  ".join(list(codigo))

    html = f"""
    <div style="font-family:Arial,sans-serif;max-width:600px;margin:0 auto;color:#1a1a1a;">
      <div style="background:#1C0B2E;padding:24px 32px;border-radius:16px 16px 0 0;">
        <h1 style="color:#fff;font-size:22px;margin:0;font-weight:800;">Workin</h1>
      </div>
      <div style="background:#fff;padding:40px 32px;border:1px solid #eee;
                  border-top:none;border-radius:0 0 16px 16px;">
        <h2 style="font-size:20px;font-weight:800;margin:0 0 8px 0;">Redefinição de senha</h2>
        <p style="color:#666;font-size:14px;margin:0 0 28px 0;line-height:1.6;">
          Recebemos uma solicitação para redefinir a senha da sua conta Workin.<br>
          Use o código abaixo no aplicativo para criar uma nova senha.<br>
          O código expira em <strong>1 hora</strong>.
        </p>

        <div style="text-align:center;margin:0 0 28px 0;">
          <div style="display:inline-block;background:#f4f3ff;border:2px solid #6c63ff;
                      border-radius:16px;padding:20px 40px;">
            <p style="margin:0 0 4px 0;font-size:12px;color:#888;letter-spacing:1px;text-transform:uppercase;">
              Seu código de verificação
            </p>
            <p style="margin:0;font-size:38px;font-weight:800;letter-spacing:8px;color:#1C0B2E;">
              {digits}
            </p>
          </div>
        </div>

        <p style="color:#888;font-size:13px;margin:0 0 8px 0;">
          ⚠️ Se você não solicitou a redefinição, ignore este e-mail.
          Sua senha permanece a mesma.
        </p>
        <hr style="border:none;border-top:1px solid #eee;margin:24px 0;">
        <p style="color:#bbb;font-size:12px;margin:0;">Workin — Marketplace de Serviços</p>
      </div>
    </div>
    """

    return await send_email(
        to=to,
        subject="Código de verificação — Workin",
        html=html,
    )
