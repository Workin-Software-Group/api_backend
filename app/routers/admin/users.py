import secrets
from datetime import datetime, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_admin, redis_client, revoke_user_sessions
from app.core.email import send_password_reset
from app.core.responses import error_response, success_response
from app.models.models import (
    Carteira,
    ContaBancaria,
    Denuncia,
    Disputa,
    OrdemServico,
    Prestador,
    Usuario,
    Verificacao,
)
from app.schemas.admin import (
    ActivateUserRequest,
    AdminReasonRequest,
    AdminUserUpdate,
    ProviderStatusRequest,
)
from app.services.admin import iso, log_admin_action, money, notify, paginate

router = APIRouter()


def _user_dict(u: Usuario) -> dict:
    return {
        "id": u.id,
        "nome": u.nome,
        "email": u.email,
        "cpf": u.cpf,
        "telefone": u.telefone,
        "tipo_usuario": u.tipo_usuario,
        "foto_perfil": u.foto_perfil,
        "is_ativo": u.is_ativo,
        "is_verificado": u.is_verificado,
        "email_verificado": u.email_verificado,
        "is_admin": u.is_admin,
        "ultimo_login": iso(u.ultimo_login),
        "criado_em": iso(u.criado_em),
    }


def _snapshot(u: Usuario) -> dict:
    return {k: getattr(u, k) for k in ("nome", "email", "telefone", "cpf", "tipo_usuario", "is_ativo")}


async def _get_user(db: AsyncSession, user_id: str) -> Optional[Usuario]:
    result = await db.execute(select(Usuario).where(Usuario.id == user_id))
    return result.scalar_one_or_none()


@router.get("/users")
async def list_users(
    q: Optional[str] = Query(None, min_length=2, description="Busca por nome, e-mail, CPF ou telefone"),
    is_ativo: Optional[bool] = Query(None),
    tipo_usuario: Optional[str] = Query(None),
    is_verificado: Optional[bool] = Query(None),
    limit: int = Query(20, le=100),
    cursor: Optional[str] = Query(None),
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    query = select(Usuario)
    if q:
        termo = f"%{q.strip()}%"
        digitos = "".join(ch for ch in q if ch.isdigit())
        filtros = [Usuario.nome.ilike(termo), Usuario.email.ilike(termo)]
        if digitos:
            filtros += [Usuario.cpf.like(f"%{digitos}%"), Usuario.telefone.like(f"%{digitos}%")]
        query = query.where(or_(*filtros))
    if is_ativo is not None:
        query = query.where(Usuario.is_ativo == is_ativo)
    if tipo_usuario:
        query = query.where(Usuario.tipo_usuario == tipo_usuario)
    if is_verificado is not None:
        query = query.where(Usuario.is_verificado == is_verificado)

    page, meta = await paginate(db, query, Usuario.criado_em, limit, cursor)
    return success_response([_user_dict(u) for u in page], meta=meta)


@router.get("/users/{user_id}")
async def get_user_detail(
    user_id: str,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    user = await _get_user(db, user_id)
    if not user:
        return error_response("NOT_FOUND", "Usuário não encontrado", status_code=404)

    prestador = (await db.execute(select(Prestador).where(Prestador.usuario_id == user.id))).scalar_one_or_none()
    carteira = (await db.execute(select(Carteira).where(Carteira.usuario_id == user.id))).scalar_one_or_none()
    contas = (await db.execute(select(ContaBancaria).where(ContaBancaria.usuario_id == user.id))).scalars().all()
    verificacoes = (
        await db.execute(
            select(Verificacao).where(Verificacao.usuario_id == user.id).order_by(Verificacao.criado_em.desc())
        )
    ).scalars().all()

    participa = OrdemServico.cliente_id == user.id
    if prestador:
        participa = or_(participa, OrdemServico.prestador_id == prestador.id)

    ordens_recentes = (
        await db.execute(select(OrdemServico).where(participa).order_by(OrdemServico.criado_em.desc()).limit(10))
    ).scalars().all()
    total_os_cliente = (
        await db.execute(select(func.count()).select_from(OrdemServico).where(OrdemServico.cliente_id == user.id))
    ).scalar() or 0
    total_os_prestador = 0
    denuncias_recebidas = 0
    if prestador:
        total_os_prestador = (
            await db.execute(
                select(func.count()).select_from(OrdemServico).where(OrdemServico.prestador_id == prestador.id)
            )
        ).scalar() or 0
        denuncias_recebidas = (
            await db.execute(
                select(func.count()).select_from(Denuncia).where(Denuncia.prestador_id == prestador.id)
            )
        ).scalar() or 0
    disputas = (
        await db.execute(
            select(Disputa)
            .join(OrdemServico, OrdemServico.id == Disputa.ordem_servico_id)
            .where(participa)
            .order_by(Disputa.criado_em.desc())
            .limit(10)
        )
    ).scalars().all()

    data = _user_dict(user)
    data.update(
        {
            "prestador": {
                "id": prestador.id,
                "descricao": prestador.descricao,
                "avaliacao": money(prestador.avaliacao),
                "total_avaliacoes": prestador.total_avaliacoes,
                "total_servicos": prestador.total_servicos,
                "taxa_cancelamento": money(prestador.taxa_cancelamento),
                "is_ativo": prestador.is_ativo,
                "denuncias_recebidas": denuncias_recebidas,
            }
            if prestador
            else None,
            "carteira": {
                "id": carteira.id,
                "saldo": money(carteira.saldo) or 0,
                "saldo_bloqueado": money(carteira.saldo_bloqueado) or 0,
            }
            if carteira
            else None,
            "contas_bancarias": [
                {
                    "id": c.id,
                    "banco": c.banco,
                    "agencia": c.agencia,
                    "conta": c.conta,
                    "tipo_conta": c.tipo_conta,
                    "titular": c.titular,
                    "is_principal": c.is_principal,
                    "is_verificada": c.is_verificada,
                    "is_bloqueada": c.is_bloqueada,
                }
                for c in contas
            ],
            "verificacoes": [
                {"id": v.id, "status": v.status, "motivo_recusa": v.motivo_recusa, "criado_em": iso(v.criado_em)}
                for v in verificacoes
            ],
            "estatisticas": {
                "total_os_cliente": total_os_cliente,
                "total_os_prestador": total_os_prestador,
            },
            "ordens_recentes": [
                {
                    "id": o.id,
                    "codigo_os": o.codigo_os,
                    "status": o.status,
                    "valor_final": money(o.valor_final),
                    "papel": "CLIENTE" if o.cliente_id == user.id else "PRESTADOR",
                    "criado_em": iso(o.criado_em),
                }
                for o in ordens_recentes
            ],
            "disputas_recentes": [
                {"id": d.id, "ordem_servico_id": d.ordem_servico_id, "status": d.status, "criado_em": iso(d.criado_em)}
                for d in disputas
            ],
        }
    )
    return success_response(data)


@router.patch("/users/{user_id}")
async def update_user(
    user_id: str,
    body: AdminUserUpdate,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    user = await _get_user(db, user_id)
    if not user:
        return error_response("NOT_FOUND", "Usuário não encontrado", status_code=404)

    changes = body.model_dump(exclude_unset=True, exclude={"motivo"})
    if not changes:
        return error_response("NO_CHANGES", "Nenhum campo para atualizar", status_code=400)

    if "email" in changes and changes["email"] != user.email:
        exists = await db.execute(select(Usuario.id).where(Usuario.email == changes["email"], Usuario.id != user.id))
        if exists.scalar_one_or_none():
            return error_response("EMAIL_IN_USE", "E-mail já cadastrado", field="email", status_code=409)

    antes = _snapshot(user)
    for field, value in changes.items():
        setattr(user, field, value.value if hasattr(value, "value") else value)
    if "email" in changes and changes["email"] != antes["email"]:
        user.email_verificado = False

    log_admin_action(db, admin, "usuario", user.id, "ADMIN_USUARIO_EDITADO", body.motivo, antes, _snapshot(user))
    notify(db, user.id, "Seus dados cadastrais foram atualizados", body.motivo, "usuario", user.id)
    await db.commit()
    return success_response(_user_dict(user))


@router.patch("/users/{user_id}/activate")
async def activate_user(
    user_id: str,
    body: ActivateUserRequest,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    user = await _get_user(db, user_id)
    if not user:
        return error_response("NOT_FOUND", "Usuário não encontrado", status_code=404)
    if user.id == admin.id and not body.is_ativo:
        return error_response("INVALID_OPERATION", "Você não pode desativar a própria conta", status_code=400)

    antes = user.is_ativo
    user.is_ativo = body.is_ativo
    log_admin_action(
        db,
        admin,
        "usuario",
        user.id,
        "ADMIN_USUARIO_ATIVADO" if body.is_ativo else "ADMIN_USUARIO_DESATIVADO",
        body.motivo,
        {"is_ativo": antes},
        {"is_ativo": user.is_ativo},
    )
    await db.commit()
    if not body.is_ativo:
        await revoke_user_sessions(user.id)
    return success_response(
        {
            "id": user.id,
            "is_ativo": user.is_ativo,
            "message": "Conta ativada" if body.is_ativo else "Conta desativada",
        }
    )


@router.post("/users/{user_id}/revoke-sessions")
async def revoke_sessions(
    user_id: str,
    body: AdminReasonRequest,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    user = await _get_user(db, user_id)
    if not user:
        return error_response("NOT_FOUND", "Usuário não encontrado", status_code=404)

    await revoke_user_sessions(user.id)
    log_admin_action(db, admin, "usuario", user.id, "ADMIN_SESSOES_REVOGADAS", body.motivo)
    await db.commit()
    return success_response({"id": user.id, "message": "Todas as sessões do usuário foram encerradas"})


@router.post("/users/{user_id}/reset-password")
async def force_password_reset(
    user_id: str,
    body: AdminReasonRequest,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    user = await _get_user(db, user_id)
    if not user:
        return error_response("NOT_FOUND", "Usuário não encontrado", status_code=404)

    # Mesmo fluxo de /auth/forgot-password: o usuário recebe um código e define a nova senha.
    codigo = str(secrets.randbelow(900000) + 100000)
    user.reset_token = codigo
    user.reset_token_expires = datetime.utcnow() + timedelta(hours=1)
    log_admin_action(db, admin, "usuario", user.id, "ADMIN_RESET_SENHA", body.motivo)
    await db.commit()

    await redis_client.delete(f"reset_attempts:{user.email}")
    await revoke_user_sessions(user.id)
    enviado = await send_password_reset(to=user.email, codigo=codigo)
    return success_response(
        {
            "id": user.id,
            "email_enviado": bool(enviado),
            "message": "Sessões encerradas e código de redefinição enviado ao e-mail do usuário",
        }
    )


@router.patch("/providers/{prestador_id}/status")
async def set_provider_status(
    prestador_id: str,
    body: ProviderStatusRequest,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Prestador).where(Prestador.id == prestador_id))
    prestador = result.scalar_one_or_none()
    if not prestador:
        return error_response("NOT_FOUND", "Prestador não encontrado", status_code=404)

    antes = prestador.is_ativo
    prestador.is_ativo = body.is_ativo
    log_admin_action(
        db,
        admin,
        "prestador",
        prestador.id,
        "ADMIN_PRESTADOR_REATIVADO" if body.is_ativo else "ADMIN_PRESTADOR_SUSPENSO",
        body.motivo,
        {"is_ativo": antes},
        {"is_ativo": prestador.is_ativo},
    )
    notify(
        db,
        prestador.usuario_id,
        "Seu perfil de prestador foi reativado" if body.is_ativo else "Seu perfil de prestador foi suspenso",
        body.motivo,
        "prestador",
        prestador.id,
    )
    await db.commit()
    return success_response({"id": prestador.id, "is_ativo": prestador.is_ativo})
