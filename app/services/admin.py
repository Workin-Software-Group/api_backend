"""Utilitários compartilhados pelas rotas de administração: auditoria, notificação e paginação."""
from datetime import datetime
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.responses import AppError
from app.models.models import LogAtividade, Notificacao, Usuario


def iso(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() if value else None


def money(value: Any) -> Optional[float]:
    return float(value) if value is not None else None


def _jsonable(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value


def log_admin_action(
    db: AsyncSession,
    admin: Usuario,
    entidade: str,
    entidade_id: Optional[str],
    acao: str,
    motivo: Optional[str] = None,
    antes: Optional[dict] = None,
    depois: Optional[dict] = None,
    extra: Optional[dict] = None,
) -> None:
    """Registra uma ação administrativa no LogAtividade. Entra na mesma transação da alteração."""
    dados: dict = {"admin": True}
    if motivo:
        dados["motivo"] = motivo
    if antes is not None:
        dados["antes"] = antes
    if depois is not None:
        dados["depois"] = depois
    if extra:
        dados.update(extra)
    db.add(
        LogAtividade(
            usuario_id=admin.id,
            entidade=entidade,
            entidade_id=entidade_id,
            acao=acao,
            dados=_jsonable(dados),
        )
    )


def notify(
    db: AsyncSession,
    usuario_id: Optional[str],
    titulo: str,
    corpo: Optional[str] = None,
    entidade: Optional[str] = None,
    entidade_id: Optional[str] = None,
    tipo: str = "AVISO_ADMIN",
) -> None:
    if not usuario_id:
        return
    db.add(
        Notificacao(
            usuario_id=usuario_id,
            titulo=titulo,
            corpo=corpo,
            tipo=tipo,
            entidade=entidade,
            entidade_id=entidade_id,
        )
    )


def parse_cursor(cursor: Optional[str]) -> Optional[datetime]:
    if not cursor:
        return None
    try:
        return datetime.fromisoformat(cursor)
    except ValueError:
        raise AppError(400, "INVALID_CURSOR", "Cursor inválido", field="cursor")


async def paginate(db: AsyncSession, query, column, limit: int, cursor: Optional[str], ascending: bool = False):
    """Paginação por cursor de timestamp. Retorna (itens_da_pagina, meta)."""
    cursor_dt = parse_cursor(cursor)
    if cursor_dt is not None:
        query = query.where(column > cursor_dt if ascending else column < cursor_dt)
    query = query.order_by(column.asc() if ascending else column.desc()).limit(limit + 1)

    result = await db.execute(query)
    items = result.scalars().all()
    has_more = len(items) > limit
    page = items[:limit]
    last_value = getattr(page[-1], column.key) if page else None
    next_cursor = last_value.isoformat() if has_more and last_value else None
    return page, {"has_more": has_more, "next_cursor": next_cursor}
