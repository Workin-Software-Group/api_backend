from datetime import datetime, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import func, select
from app.core.config import settings
from app.core.database import get_db
from app.core.datas import horario_br
from app.core.dependencies import get_current_user
from app.core.email import send_pix_key_changed
from app.models.models import Usuario, ContaBancaria
from app.schemas.bank_accounts import BankAccountCreate
from app.core.responses import success_response, error_response
from app.services.notifications import notify
from app.services.pix_keys import mask_key, normalize_document, normalize_key

router = APIRouter()


def _account_to_dict(a: ContaBancaria) -> dict:
    return {
        "id": a.id,
        "tipo_conta": a.tipo_conta,
        "tipo_chave": a.tipo_chave_pix,
        "chave_pix": a.chave_pix,
        "chave_mascarada": mask_key(a.tipo_chave_pix, a.chave_pix) if a.tipo_chave_pix else None,
        "titular": a.titular,
        "cpf_cnpj": a.cpf_cnpj,
        "is_principal": a.is_principal,
        "is_verificada": a.is_verificada,
        "is_bloqueada": a.is_bloqueada,
        "liberada_em": a.liberada_em.isoformat() + "Z" if a.liberada_em else None,
        "criado_em": a.criado_em.isoformat() if a.criado_em else None,
    }


@router.get("")
async def list_bank_accounts(
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(ContaBancaria)
        .where(ContaBancaria.usuario_id == current_user.id, ContaBancaria.removida_em.is_(None))
        .order_by(ContaBancaria.criado_em.desc())
    )
    accounts = result.scalars().all()
    return success_response([_account_to_dict(a) for a in accounts])


@router.post("", status_code=201)
async def save_pix_key(
    body: BankAccountCreate,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Cadastra ou troca a chave Pix de recebimento (uma ativa por usuário).

    Depois de uma troca a nova chave fica PIX_KEY_HOLD_HOURS sem aceitar saque: é o que dá tempo
    ao dono da conta de reagir se ela for invadida. Só a primeira chave da conta fica livre.
    """
    tipo = body.tipo_chave.value
    chave = normalize_key(tipo, body.chave)
    documento = normalize_document(body.cpf_cnpj)
    if tipo in ("CPF", "CNPJ") and chave != documento:
        return error_response(
            "PIX_KEY_NOT_OWNER", "A chave precisa ser o CPF ou CNPJ do titular", field="chave", status_code=422
        )
    if len(documento) == 11 and current_user.cpf and documento != current_user.cpf:
        return error_response(
            "PIX_KEY_NOT_OWNER", "A chave precisa estar no seu CPF", field="cpf_cnpj", status_code=403
        )

    # Trava o usuário: dois cadastros simultâneos não podem furar a chave única nem a carência.
    await db.execute(select(Usuario.id).where(Usuario.id == current_user.id).with_for_update())

    atual = await db.scalar(
        select(ContaBancaria).where(ContaBancaria.usuario_id == current_user.id, ContaBancaria.removida_em.is_(None))
    )
    if atual is not None and (atual.tipo_chave_pix, atual.chave_pix) == (tipo, chave):
        return success_response(_account_to_dict(atual))

    ja_teve_chave = await db.scalar(
        select(func.count()).select_from(ContaBancaria).where(ContaBancaria.usuario_id == current_user.id)
    )
    agora = datetime.utcnow()
    if atual is not None:
        atual.removida_em = agora
        await db.flush()

    account = ContaBancaria(
        usuario_id=current_user.id,
        # O painel do gestor lê estas colunas, que são obrigatórias; o saque usa a chave.
        banco="PIX",
        agencia="-",
        conta="-",
        tipo_conta="PIX",
        tipo_chave_pix=tipo,
        chave_pix=chave,
        titular=body.titular.strip(),
        cpf_cnpj=documento,
        is_principal=True,
        liberada_em=agora + timedelta(hours=settings.PIX_KEY_HOLD_HOURS) if ja_teve_chave else None,
    )
    db.add(account)
    if ja_teve_chave:
        notify(
            db, current_user.id, "AVISO_ADMIN", "Chave Pix alterada",
            f"Sua chave Pix de recebimento mudou. Saques ficam bloqueados até {horario_br(account.liberada_em)}.",
        )
    await db.commit()
    await db.refresh(account)

    if ja_teve_chave:
        await send_pix_key_changed(
            current_user.email, current_user.nome, mask_key(tipo, chave), horario_br(account.liberada_em)
        )
    return success_response(_account_to_dict(account), status_code=201)


@router.delete("/{account_id}")
async def delete_bank_account(
    account_id: str,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(ContaBancaria).where(
            ContaBancaria.id == account_id,
            ContaBancaria.usuario_id == current_user.id,
            ContaBancaria.removida_em.is_(None),
        )
    )
    account = result.scalar_one_or_none()
    if not account:
        return error_response("NOT_FOUND", "Conta bancária não encontrada", status_code=404)

    # Remoção lógica: saques antigos apontam para ela, e a próxima chave ainda cumpre a carência.
    account.removida_em = datetime.utcnow()
    await db.commit()
    return success_response({"message": "Conta bancária removida com sucesso"})
