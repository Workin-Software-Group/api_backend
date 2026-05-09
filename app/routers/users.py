from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.core.security import verify_password, hash_password
from app.models.models import Usuario, Prestador
from app.schemas.users import UpdateUserRequest, ChangePasswordRequest, DeleteAccountRequest
from app.core.responses import success_response, error_response

router = APIRouter()


def _user_to_dict(user: Usuario) -> dict:
    return {
        "id": user.id,
        "nome": user.nome,
        "email": user.email,
        "telefone": user.telefone,
        "tipo_usuario": user.tipo_usuario,
        "is_verificado": user.is_verificado,
        "is_ativo": user.is_ativo,
        "foto_perfil": user.foto_perfil,
        "ultimo_login": user.ultimo_login.isoformat() if user.ultimo_login else None,
        "criado_em": user.criado_em.isoformat() if user.criado_em else None,
    }


@router.get("/me")
async def get_me(current_user: Usuario = Depends(get_current_user)):
    return success_response(_user_to_dict(current_user))


@router.put("/me")
async def update_me(
    body: UpdateUserRequest,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if body.nome is not None:
        current_user.nome = body.nome
    if body.telefone is not None:
        current_user.telefone = body.telefone
    if body.foto_perfil is not None:
        current_user.foto_perfil = body.foto_perfil
    await db.commit()
    await db.refresh(current_user)
    return success_response(_user_to_dict(current_user))


@router.patch("/me/password")
async def change_password(
    body: ChangePasswordRequest,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if not verify_password(body.senha_atual, current_user.senha_hash):
        return error_response("WRONG_PASSWORD", "Senha atual incorreta", field="senha_atual", status_code=400)

    current_user.senha_hash = hash_password(body.nova_senha)
    await db.commit()
    return success_response({"message": "Senha alterada com sucesso"})


@router.delete("/me")
async def delete_account(
    body: DeleteAccountRequest,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if not verify_password(body.senha, current_user.senha_hash):
        return error_response("WRONG_PASSWORD", "Senha incorreta", field="senha", status_code=400)

    current_user.is_ativo = False
    await db.commit()
    return success_response({"message": "Conta desativada com sucesso"})


@router.get("/{user_id}/public")
async def get_user_public(user_id: str, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Usuario).where(Usuario.id == user_id, Usuario.is_ativo == True))
    user = result.scalar_one_or_none()
    if not user:
        return error_response("USER_NOT_FOUND", "Usuário não encontrado", status_code=404)

    prestador_data = None
    if user.prestador:
        p = user.prestador
        prestador_data = {
            "id": p.id,
            "avaliacao": float(p.avaliacao) if p.avaliacao else 0,
            "total_avaliacoes": p.total_avaliacoes,
            "total_servicos": p.total_servicos,
            "descricao": p.descricao,
            "is_ativo": p.is_ativo,
        }

    return success_response(
        {
            "id": user.id,
            "nome": user.nome,
            "foto_perfil": user.foto_perfil,
            "prestador": prestador_data,
        }
    )
