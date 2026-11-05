from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import get_db
from app.core.dependencies import get_current_admin
from app.core.responses import error_response, success_response
from app.models.models import ContaBancaria, Saque, Usuario
from app.schemas.admin import (
    AdminReasonRequest,
    BankAccountBlockRequest,
    WithdrawalCompleteRequest,
    WithdrawalRejectRequest,
)
from app.services import escrow
from app.services.admin import iso, log_admin_action, money, notify, paginate

router = APIRouter()

PENDENTES = ("SOLICITADO", "EM_PROCESSAMENTO")

# Quem atende a fila precisa ver para quem e para onde pagar sem abrir saque por saque.
_COM_DESTINO = (selectinload(Saque.usuario), selectinload(Saque.conta_bancaria))


def _conta_dict(c: Optional[ContaBancaria]) -> Optional[dict]:
    if not c:
        return None
    return {
        "id": c.id,
        "banco": c.banco,
        "agencia": c.agencia,
        "conta": c.conta,
        "digito": c.digito,
        "tipo_conta": c.tipo_conta,
        "chave_pix": c.chave_pix,
        "tipo_chave_pix": c.tipo_chave_pix,
        "titular": c.titular,
        "cpf_cnpj": c.cpf_cnpj,
        "is_verificada": c.is_verificada,
        "is_bloqueada": c.is_bloqueada,
    }


def _saque_dict(s: Saque, conta: Optional[ContaBancaria] = None) -> dict:
    data = {
        "id": s.id,
        "usuario_id": s.usuario_id,
        "valor": money(s.valor),
        "status": s.status,
        "conta_bancaria_id": s.conta_bancaria_id,
        "codigo_transferencia": s.codigo_transferencia,
        "motivo_falha": s.motivo_falha,
        "solicitado_em": iso(s.solicitado_em),
        "processado_em": iso(s.processado_em),
    }
    if conta is not None:
        data["conta_bancaria"] = _conta_dict(conta)
    return data


def _saque_com_destino(s: Saque) -> dict:
    """Exige o saque carregado com `_COM_DESTINO`. A conta vem como null em saque sem conta vinculada."""
    return {
        **_saque_dict(s),
        "usuario_nome": s.usuario.nome if s.usuario else None,
        "conta_bancaria": _conta_dict(s.conta_bancaria),
    }


async def _lock_saque(db: AsyncSession, withdrawal_id: str) -> Optional[Saque]:
    result = await db.execute(select(Saque).where(Saque.id == withdrawal_id).with_for_update())
    return result.scalar_one_or_none()


async def _conta(db: AsyncSession, conta_id: Optional[str]) -> Optional[ContaBancaria]:
    if not conta_id:
        return None
    return (await db.execute(select(ContaBancaria).where(ContaBancaria.id == conta_id))).scalar_one_or_none()


@router.get("/withdrawals/pending")
async def list_pending_withdrawals(
    limit: int = Query(20, le=100),
    cursor: Optional[str] = Query(None),
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    query = select(Saque).options(*_COM_DESTINO).where(Saque.status.in_(PENDENTES))
    # Fila: mais antigos primeiro.
    page, meta = await paginate(db, query, Saque.solicitado_em, limit, cursor, ascending=True)
    return success_response([_saque_com_destino(s) for s in page], meta=meta)


@router.get("/withdrawals")
async def list_withdrawals(
    status: Optional[str] = Query(None),
    usuario_id: Optional[str] = Query(None),
    limit: int = Query(20, le=100),
    cursor: Optional[str] = Query(None),
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    query = select(Saque).options(*_COM_DESTINO)
    if status:
        query = query.where(Saque.status == status)
    if usuario_id:
        query = query.where(Saque.usuario_id == usuario_id)
    page, meta = await paginate(db, query, Saque.solicitado_em, limit, cursor)
    return success_response([_saque_com_destino(s) for s in page], meta=meta)


@router.get("/withdrawals/{withdrawal_id}")
async def get_withdrawal(
    withdrawal_id: str,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Saque).options(*_COM_DESTINO).where(Saque.id == withdrawal_id))
    saque = result.scalar_one_or_none()
    if not saque:
        return error_response("NOT_FOUND", "Saque não encontrado", status_code=404)
    return success_response(_saque_com_destino(saque))


@router.patch("/withdrawals/{withdrawal_id}/approve")
async def approve_withdrawal(
    withdrawal_id: str,
    body: AdminReasonRequest,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    saque = await _lock_saque(db, withdrawal_id)
    if not saque:
        return error_response("NOT_FOUND", "Saque não encontrado", status_code=404)
    if saque.status != "SOLICITADO":
        return error_response("INVALID_STATUS", "Só saques solicitados podem ser aprovados", status_code=400)

    conta = await _conta(db, saque.conta_bancaria_id)
    if conta is None:
        return error_response("BANK_ACCOUNT_NOT_FOUND", "Conta bancária do saque não existe mais", status_code=409)
    if conta.is_bloqueada:
        return error_response("BANK_ACCOUNT_BLOCKED", "Conta bancária do saque está bloqueada", status_code=409)

    saque.status = "EM_PROCESSAMENTO"
    log_admin_action(db, admin, "saque", saque.id, "ADMIN_SAQUE_APROVADO", body.motivo,
                     {"status": "SOLICITADO"}, {"status": saque.status})
    notify(db, saque.usuario_id, "Seu saque foi aprovado e está em processamento", None, "saque", saque.id)
    await db.commit()
    return success_response(_saque_dict(saque, conta))


@router.patch("/withdrawals/{withdrawal_id}/complete")
async def complete_withdrawal(
    withdrawal_id: str,
    body: WithdrawalCompleteRequest,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    saque = await _lock_saque(db, withdrawal_id)
    if not saque:
        return error_response("NOT_FOUND", "Saque não encontrado", status_code=404)
    if saque.status != "EM_PROCESSAMENTO":
        return error_response("INVALID_STATUS", "Aprove o saque antes de concluí-lo", status_code=400)

    saque.status = "CONCLUIDO"
    saque.codigo_transferencia = body.codigo_transferencia
    saque.processado_em = datetime.utcnow()
    log_admin_action(db, admin, "saque", saque.id, "ADMIN_SAQUE_CONCLUIDO", body.motivo,
                     {"status": "EM_PROCESSAMENTO"}, {"status": saque.status},
                     {"codigo_transferencia": body.codigo_transferencia})
    notify(db, saque.usuario_id, "Seu saque foi concluído", f"R$ {float(saque.valor):.2f} transferido", "saque", saque.id)
    await db.commit()
    return success_response(_saque_dict(saque))


@router.patch("/withdrawals/{withdrawal_id}/reject")
async def reject_withdrawal(
    withdrawal_id: str,
    body: WithdrawalRejectRequest,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    saque = await _lock_saque(db, withdrawal_id)
    if not saque:
        return error_response("NOT_FOUND", "Saque não encontrado", status_code=404)
    if saque.status not in PENDENTES:
        return error_response("INVALID_STATUS", "Saque já finalizado", status_code=400)

    antes = saque.status
    saque.status = body.status.value
    saque.motivo_falha = body.motivo
    saque.processado_em = datetime.utcnow()

    # O valor foi debitado da carteira ao solicitar o saque: devolve.
    wallet = await escrow.get_or_create_wallet(db, saque.usuario_id)
    valor = escrow.to_money(saque.valor)
    novo_saldo = escrow.add_wallet_movement(db, wallet, "ESTORNO_SAQUE", valor, f"Estorno do saque: {body.motivo}")

    log_admin_action(db, admin, "saque", saque.id, "ADMIN_SAQUE_RECUSADO", body.motivo,
                     {"status": antes}, {"status": saque.status}, {"valor_estornado": valor, "saldo_apos": novo_saldo})
    notify(db, saque.usuario_id, "Seu saque não foi concluído e o valor voltou à carteira", body.motivo, "saque", saque.id)
    await db.commit()
    return success_response({**_saque_dict(saque), "valor_estornado": float(valor)})


@router.patch("/bank-accounts/{account_id}/block")
async def block_bank_account(
    account_id: str,
    body: BankAccountBlockRequest,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(ContaBancaria).where(ContaBancaria.id == account_id).with_for_update())
    conta = result.scalar_one_or_none()
    if not conta:
        return error_response("NOT_FOUND", "Conta bancária não encontrada", status_code=404)

    antes = conta.is_bloqueada
    conta.is_bloqueada = body.is_bloqueada
    log_admin_action(
        db, admin, "conta_bancaria", conta.id,
        "ADMIN_CONTA_BLOQUEADA" if body.is_bloqueada else "ADMIN_CONTA_DESBLOQUEADA",
        body.motivo, {"is_bloqueada": antes}, {"is_bloqueada": conta.is_bloqueada},
    )
    notify(
        db, conta.usuario_id,
        "Uma conta bancária sua foi bloqueada para saques" if body.is_bloqueada else "Sua conta bancária foi desbloqueada",
        body.motivo, "conta_bancaria", conta.id,
    )
    await db.commit()
    return success_response(_conta_dict(conta))
