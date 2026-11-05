from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from sqlalchemy.orm import selectinload
from typing import Optional
from datetime import datetime, timedelta, timezone
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.core.config import settings
from app.core.datas import horario_br
from app.models.models import Usuario, Carteira, MovimentoCarteira, ContaBancaria, Saque
from app.schemas.withdrawals import WithdrawalCreate
from app.core.responses import success_response, error_response
from app.services.escrow import to_money
from app.services.pix_keys import mask_key

router = APIRouter()

# Pedido igual dentro desse intervalo é duplo toque, não um segundo saque.
DUPLICATE_WINDOW = timedelta(seconds=60)


def _destino(conta: Optional[ContaBancaria]) -> Optional[str]:
    if conta is None or not conta.tipo_chave_pix:
        return None
    return mask_key(conta.tipo_chave_pix, conta.chave_pix)


def _saque_to_dict(s: Saque, conta: Optional[ContaBancaria] = None) -> dict:
    return {
        "id": s.id,
        "valor": float(s.valor) if s.valor else None,
        "status": s.status,
        "conta_bancaria_id": s.conta_bancaria_id,
        "codigo_transferencia": s.codigo_transferencia,
        "motivo_falha": s.motivo_falha,
        "destino": _destino(conta),
        "solicitado_em": s.solicitado_em.isoformat() if s.solicitado_em else None,
        "processado_em": s.processado_em.isoformat() if s.processado_em else None,
    }


@router.post("", status_code=201)
async def create_withdrawal(
    body: WithdrawalCreate,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if not current_user.is_verificado:
        return error_response(
            "KYC_REQUIRED",
            "É necessário concluir a verificação de identidade (KYC) para sacar",
            status_code=403,
        )

    valor = to_money(body.valor)
    if valor < to_money(settings.MIN_WITHDRAWAL_AMOUNT):
        return error_response(
            "MIN_AMOUNT",
            f"Valor mínimo de saque é R$ {settings.MIN_WITHDRAWAL_AMOUNT:.2f}",
            status_code=400,
        )
    if valor > to_money(settings.MAX_WITHDRAWAL_AMOUNT):
        return error_response(
            "MAX_AMOUNT",
            f"Valor máximo de saque é R$ {settings.MAX_WITHDRAWAL_AMOUNT:.2f}",
            status_code=400,
        )

    # Trava a carteira antes das checagens de saldo e limite diário: saques simultâneos do mesmo
    # usuário passam a ser processados um de cada vez.
    wallet_result = await db.execute(
        select(Carteira).where(Carteira.usuario_id == current_user.id).with_for_update()
    )
    wallet = wallet_result.scalar_one_or_none()

    # Check daily limit
    today = datetime.utcnow().date()
    daily_result = await db.execute(
        select(func.sum(Saque.valor)).where(
            Saque.usuario_id == current_user.id,
            Saque.status.in_(["SOLICITADO", "EM_PROCESSAMENTO", "CONCLUIDO"]),
            func.date(Saque.solicitado_em) == today,
        )
    )
    daily_total = to_money(daily_result.scalar())
    if daily_total + valor > to_money(settings.DAILY_WITHDRAWAL_LIMIT):
        return error_response(
            "DAILY_LIMIT_EXCEEDED",
            f"Limite diário de R$ {settings.DAILY_WITHDRAWAL_LIMIT:.2f} atingido",
            status_code=400,
        )

    # Validate bank account ownership
    account_result = await db.execute(
        select(ContaBancaria).where(
            ContaBancaria.id == body.conta_bancaria_id,
            ContaBancaria.usuario_id == current_user.id,
            ContaBancaria.removida_em.is_(None),
        )
    )
    account = account_result.scalar_one_or_none()
    if not account:
        return error_response("NOT_FOUND", "Conta bancária não encontrada", status_code=404)
    if account.is_bloqueada:
        return error_response(
            "BANK_ACCOUNT_BLOCKED",
            "Esta conta bancária está bloqueada para saques. Fale com o suporte.",
            field="conta_bancaria_id",
            status_code=403,
        )

    if account.liberada_em and account.liberada_em > datetime.utcnow():
        return error_response(
            "PIX_KEY_ON_HOLD",
            f"Sua chave Pix foi alterada há pouco. Por segurança, o saque libera em {horario_br(account.liberada_em)}.",
            status_code=403,
        )

    # Duplo toque no botão: a carteira já está travada, então a checagem não tem corrida.
    repetido = await db.scalar(
        select(Saque.id).where(
            Saque.usuario_id == current_user.id,
            Saque.conta_bancaria_id == body.conta_bancaria_id,
            Saque.valor == valor,
            Saque.status == "SOLICITADO",
            Saque.solicitado_em >= datetime.utcnow() - DUPLICATE_WINDOW,
        ).limit(1)
    )
    if repetido:
        return error_response("DUPLICATE_WITHDRAWAL", "Este saque acabou de ser solicitado", status_code=409)

    # Check wallet balance
    if not wallet or to_money(wallet.saldo) < valor:
        return error_response("INSUFFICIENT_BALANCE", "Saldo insuficiente", status_code=400)

    # Deduct from wallet
    novo_saldo = to_money(wallet.saldo) - valor
    wallet.saldo = novo_saldo

    movimento = MovimentoCarteira(
        carteira_id=wallet.id,
        tipo="SAQUE",
        valor=-valor,
        saldo_apos=novo_saldo,
        descricao="Saque via Pix",
    )
    db.add(movimento)

    saque = Saque(
        usuario_id=current_user.id,
        conta_bancaria_id=body.conta_bancaria_id,
        valor=valor,
        status="SOLICITADO",
    )
    db.add(saque)
    await db.commit()
    await db.refresh(saque)
    return success_response(_saque_to_dict(saque, account), status_code=201)


@router.get("")
async def list_withdrawals(
    limit: int = Query(20, le=100),
    cursor: Optional[str] = Query(None),
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    query = select(Saque).where(Saque.usuario_id == current_user.id).options(selectinload(Saque.conta_bancaria))
    if cursor:
        query = query.where(Saque.solicitado_em < cursor)
    query = query.order_by(Saque.solicitado_em.desc()).limit(limit + 1)

    result = await db.execute(query)
    items = result.scalars().all()
    has_more = len(items) > limit
    page = items[:limit]
    next_cursor = page[-1].solicitado_em.isoformat() if has_more and page else None

    return success_response(
        [_saque_to_dict(s, s.conta_bancaria) for s in page],
        meta={"has_more": has_more, "next_cursor": next_cursor},
    )


@router.get("/{withdrawal_id}")
async def get_withdrawal(
    withdrawal_id: str,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Saque)
        .where(Saque.id == withdrawal_id, Saque.usuario_id == current_user.id)
        .options(selectinload(Saque.conta_bancaria))
    )
    saque = result.scalar_one_or_none()
    if not saque:
        return error_response("NOT_FOUND", "Saque não encontrado", status_code=404)
    return success_response(_saque_to_dict(saque, saque.conta_bancaria))
