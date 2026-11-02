"""Datas: o banco grava UTC sem fuso; o usuário vê horário de Brasília."""
from datetime import datetime, timezone
from typing import Optional
from zoneinfo import ZoneInfo

BR_TZ = ZoneInfo("America/Sao_Paulo")


def para_utc(valor: datetime) -> datetime:
    """Converte para UTC sem fuso (padrão do banco). Datas sem fuso já são tratadas como UTC."""
    if valor.tzinfo is None:
        return valor
    return valor.astimezone(timezone.utc).replace(tzinfo=None)


def horario_br(valor: Optional[datetime]) -> str:
    """'10/11/2026 às 10:00' no horário de Brasília, a partir de uma data UTC do banco."""
    if valor is None:
        return ""
    return valor.replace(tzinfo=timezone.utc).astimezone(BR_TZ).strftime("%d/%m/%Y às %H:%M")
