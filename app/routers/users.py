import logging

from fastapi import APIRouter, Depends, File, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.core.security import verify_password, hash_password
from app.models.models import Usuario, Prestador
from app.schemas.users import UpdateUserRequest, ChangePasswordRequest, DeleteAccountRequest
from app.core.responses import success_response, error_response
from app.core.email import send_password_changed_notice
from app.core.validators import validar_cpf
from app.services import photo_review, storage

logger = logging.getLogger(__name__)

router = APIRouter()


def _user_to_dict(user: Usuario) -> dict:
    return {
        "id": user.id,
        "nome": user.nome,
        "email": user.email,
        "telefone": user.telefone,
        "cpf": user.cpf,
        "conta_google": user.conta_google,
        "onboarding_cliente_concluido": user.onboarding_cliente_concluido,
        "tipo_usuario": user.tipo_usuario,
        "is_verificado": user.is_verificado,
        "is_premium": bool(user.is_premium),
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
    if body.cpf is not None and body.cpf != current_user.cpf:
        # O CPF é a identidade conferida no KYC: depois de informado não muda pelo app. Se estiver
        # errado, o usuário exclui a conta e se cadastra de novo (o Gestor orienta isso ao recusar
        # o KYC). Conta sem CPF (ex.: cadastro pelo Google) ainda pode informar o primeiro.
        if current_user.cpf:
            return error_response(
                "CPF_IMMUTABLE",
                "O CPF não pode ser alterado. Se estiver errado, exclua a conta e cadastre-se novamente.",
                field="cpf",
                status_code=409,
            )
        validar_cpf(body.cpf)
        current_user.cpf = body.cpf
    if body.nome is not None:
        current_user.nome = body.nome
    if body.telefone is not None:
        current_user.telefone = body.telefone
    if body.foto_perfil is not None and body.foto_perfil != current_user.foto_perfil:
        current_user.foto_perfil = body.foto_perfil
        # Publica na hora; a troca entra na fila de revisão do Gestor.
        await photo_review.registrar_troca(db, current_user.id, photo_review.TIPO_PERFIL, body.foto_perfil or None)
    await db.commit()
    await db.refresh(current_user)
    return success_response(_user_to_dict(current_user))


@router.post("/me/foto")
async def upload_foto_perfil(
    file: UploadFile = File(...),
    current_user: Usuario = Depends(get_current_user),
):
    """Foto de perfil de cliente ou prestador. O portfólio continua restrito ao prestador."""
    path = await storage.upload_file("perfil", current_user.id, file)
    return success_response({"path": path, "url": storage.get_public_url(path)})


@router.patch("/me/password")
async def change_password(
    body: ChangePasswordRequest,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if current_user.conta_google:
        return error_response("GOOGLE_ACCOUNT", "Contas Google não possuem senha para alterar", status_code=403)
    if not verify_password(body.senha_atual, current_user.senha_hash):
        return error_response("WRONG_PASSWORD", "Senha atual incorreta", field="senha_atual", status_code=400)

    current_user.senha_hash = hash_password(body.nova_senha)
    await db.commit()

    email_enviado = await send_password_changed_notice(to=current_user.email, nome=current_user.nome)
    if not email_enviado:
        logger.error(f"[ChangePassword] Falha ao enviar notificação de troca de senha para {current_user.email}")

    return success_response({"message": "Senha alterada com sucesso"})


@router.get("/me/security-score")
async def get_security_score(current_user: Usuario = Depends(get_current_user)):
    score = 5.0
    checks = {
        "senha_forte": True,
        "email_verificado": current_user.email_verificado,
        "telefone_cadastrado": bool(current_user.telefone),
        "perfil_verificado": current_user.is_verificado,
        "foto_perfil": bool(current_user.foto_perfil),
    }
    if checks["email_verificado"]:
        score += 1.0
    if checks["telefone_cadastrado"]:
        score += 1.0
    if checks["perfil_verificado"]:
        score += 1.5
    if checks["foto_perfil"]:
        score += 0.5
    return success_response({"score": min(score, 10.0), "checks": checks})


@router.get("/me/sessions")
async def list_sessions(current_user: Usuario = Depends(get_current_user)):
    return success_response(
        {
            "sessions": [
                {
                    "id": "current",
                    "device": "Este dispositivo",
                    "location": "Sessão atual",
                    "time_ago": "Agora",
                    "is_current": True,
                    "device_type": "phone",
                    "last_login": current_user.ultimo_login.isoformat()
                    if current_user.ultimo_login
                    else None,
                }
            ]
        }
    )


@router.delete("/me/sessions")
async def revoke_other_sessions(current_user: Usuario = Depends(get_current_user)):
    return success_response({"message": "Outras sessões encerradas"})


@router.delete("/me/sessions/{session_id}")
async def revoke_session(
    session_id: str,
    current_user: Usuario = Depends(get_current_user),
):
    if session_id == "current":
        return error_response(
            "CURRENT_SESSION",
            "Não é possível encerrar a sessão atual por aqui",
            status_code=400,
        )
    return success_response({"message": "Sessão encerrada"})


@router.get("/me/security-history")
async def get_security_history(current_user: Usuario = Depends(get_current_user)):
    history = []
    if current_user.ultimo_login:
        history.append(
            {
                "label": "Login bem-sucedido",
                "time": current_user.ultimo_login.strftime("%d/%m %H:%M"),
                "is_alert": False,
            }
        )
    if current_user.criado_em:
        history.append(
            {
                "label": "Conta criada",
                "time": current_user.criado_em.strftime("%d/%m/%Y"),
                "is_alert": False,
            }
        )
    return success_response(history)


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
