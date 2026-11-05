"""
EmailService — um método por tipo de e-mail transacional enviado pela plataforma.
"""
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from jinja2 import Environment, FileSystemLoader, select_autoescape

from app.core.email.client import send

_BR_TZ = ZoneInfo("America/Sao_Paulo")

_TEMPLATES_DIR = Path(__file__).parent / "templates"
_env = Environment(
    loader=FileSystemLoader(_TEMPLATES_DIR),
    autoescape=select_autoescape(["html"]),
)


def _spaced_digits(codigo: str) -> str:
    return "  ".join(list(codigo))


async def send_password_reset(to: str, codigo: str) -> bool:
    html = _env.get_template("reset_password.html").render(digits=_spaced_digits(codigo))
    return await send(to=to, subject="Código de verificação — Workin", html=html)


async def send_verification_email(to: str, nome: str, codigo: str) -> bool:
    html = _env.get_template("verify_email.html").render(
        nome=nome, digits=_spaced_digits(codigo)
    )
    return await send(to=to, subject="Confirme seu e-mail — Workin", html=html)


async def send_pix_key_changed(to: str, nome: str, chave: str, liberada_em: str) -> bool:
    html = _env.get_template("pix_key_changed.html").render(nome=nome, chave=chave, liberada_em=liberada_em)
    return await send(to=to, subject="Sua chave Pix foi alterada — Workin", html=html)


async def send_ops_alert(to: str, assunto: str, linhas: list[str]) -> bool:
    quando = datetime.now(timezone.utc).astimezone(_BR_TZ).strftime("%d/%m/%Y às %H:%M")
    html = _env.get_template("ops_alert.html").render(assunto=assunto, linhas=linhas, quando=quando)
    return await send(to=to, subject=assunto, html=html)


async def send_password_changed_notice(to: str, nome: str) -> bool:
    quando = datetime.now(timezone.utc).astimezone(_BR_TZ).strftime("%d/%m/%Y às %H:%M")
    html = _env.get_template("password_changed.html").render(nome=nome, quando=quando)
    return await send(to=to, subject="Sua senha foi alterada — Workin", html=html)
