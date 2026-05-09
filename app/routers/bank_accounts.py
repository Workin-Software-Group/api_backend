from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.models import Usuario, ContaBancaria
from app.schemas.bank_accounts import BankAccountCreate
from app.core.responses import success_response, error_response

router = APIRouter()


def _account_to_dict(a: ContaBancaria) -> dict:
    return {
        "id": a.id,
        "banco": a.banco,
        "agencia": a.agencia,
        "conta": a.conta,
        "digito": a.digito,
        "tipo_conta": a.tipo_conta,
        "chave_pix": a.chave_pix,
        "titular": a.titular,
        "cpf_cnpj": a.cpf_cnpj,
        "is_principal": a.is_principal,
        "is_verificada": a.is_verificada,
        "criado_em": a.criado_em.isoformat() if a.criado_em else None,
    }


@router.get("")
async def list_bank_accounts(
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(ContaBancaria)
        .where(ContaBancaria.usuario_id == current_user.id)
        .order_by(ContaBancaria.is_principal.desc(), ContaBancaria.criado_em.desc())
    )
    accounts = result.scalars().all()
    return success_response([_account_to_dict(a) for a in accounts])


@router.post("", status_code=201)
async def create_bank_account(
    body: BankAccountCreate,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # If setting as principal, unset others
    if body.is_principal:
        existing_result = await db.execute(
            select(ContaBancaria).where(
                ContaBancaria.usuario_id == current_user.id, ContaBancaria.is_principal == True
            )
        )
        for acc in existing_result.scalars().all():
            acc.is_principal = False

    account = ContaBancaria(
        usuario_id=current_user.id,
        banco=body.banco,
        agencia=body.agencia,
        conta=body.conta,
        digito=body.digito,
        tipo_conta=body.tipo_conta.value,
        chave_pix=body.chave_pix,
        titular=body.titular,
        cpf_cnpj=body.cpf_cnpj,
        is_principal=body.is_principal or False,
    )
    db.add(account)
    await db.commit()
    await db.refresh(account)
    return success_response(_account_to_dict(account), status_code=201)


@router.delete("/{account_id}")
async def delete_bank_account(
    account_id: str,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(ContaBancaria).where(
            ContaBancaria.id == account_id, ContaBancaria.usuario_id == current_user.id
        )
    )
    account = result.scalar_one_or_none()
    if not account:
        return error_response("NOT_FOUND", "Conta bancária não encontrada", status_code=404)

    await db.delete(account)
    await db.commit()
    return success_response({"message": "Conta bancária removida com sucesso"})


@router.patch("/{account_id}/set-primary")
async def set_primary_account(
    account_id: str,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(ContaBancaria).where(
            ContaBancaria.id == account_id, ContaBancaria.usuario_id == current_user.id
        )
    )
    account = result.scalar_one_or_none()
    if not account:
        return error_response("NOT_FOUND", "Conta bancária não encontrada", status_code=404)

    # Unset all others
    all_result = await db.execute(
        select(ContaBancaria).where(
            ContaBancaria.usuario_id == current_user.id, ContaBancaria.is_principal == True
        )
    )
    for acc in all_result.scalars().all():
        acc.is_principal = False

    account.is_principal = True
    await db.commit()
    await db.refresh(account)
    return success_response(_account_to_dict(account))
