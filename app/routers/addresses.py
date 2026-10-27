from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.models.models import Usuario, Endereco
from app.schemas.addresses import AddressCreate, AddressUpdate
from app.core.responses import success_response, error_response

router = APIRouter()


def _addr_to_dict(addr: Endereco) -> dict:
    return {
        "id": addr.id,
        "apelido": addr.apelido,
        "rua": addr.rua,
        "numero": addr.numero,
        "bairro": addr.bairro,
        "cidade": addr.cidade,
        "estado": addr.estado,
        "cep": addr.cep,
        "latitude": float(addr.latitude) if addr.latitude else None,
        "longitude": float(addr.longitude) if addr.longitude else None,
        "is_principal": addr.is_principal,
        "raio_atuacao_km": addr.raio_atuacao_km,
    }


@router.get("")
async def list_addresses(
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Endereco).where(Endereco.usuario_id == current_user.id))
    addrs = result.scalars().all()
    return success_response([_addr_to_dict(a) for a in addrs])


@router.post("", status_code=201)
async def create_address(
    body: AddressCreate,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    addr = Endereco(
        usuario_id=current_user.id,
        apelido=body.apelido,
        rua=body.rua,
        numero=body.numero,
        bairro=body.bairro,
        cidade=body.cidade,
        estado=body.estado,
        cep=body.cep,
        latitude=body.latitude,
        longitude=body.longitude,
        is_principal=body.is_principal or False,
        raio_atuacao_km=body.raio_atuacao_km,
    )
    if body.is_principal:
        result = await db.execute(select(Endereco).where(Endereco.usuario_id == current_user.id))
        for existing in result.scalars().all():
            existing.is_principal = False
    db.add(addr)
    if current_user.cpf and current_user.tipo_usuario in ("CLIENTE", "AMBOS"):
        current_user.onboarding_cliente_concluido = True
    await db.commit()
    await db.refresh(addr)
    return success_response(_addr_to_dict(addr), status_code=201)


@router.put("/{address_id}")
async def update_address(
    address_id: str,
    body: AddressUpdate,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Endereco).where(Endereco.id == address_id, Endereco.usuario_id == current_user.id)
    )
    addr = result.scalar_one_or_none()
    if not addr:
        return error_response("NOT_FOUND", "Endereço não encontrado", status_code=404)

    if body.is_principal:
        result = await db.execute(
            select(Endereco).where(
                Endereco.usuario_id == current_user.id,
                Endereco.id != address_id,
            )
        )
        for existing in result.scalars().all():
            existing.is_principal = False

    for field, value in body.model_dump(exclude_none=True).items():
        setattr(addr, field, value)

    await db.commit()
    await db.refresh(addr)
    return success_response(_addr_to_dict(addr))


@router.delete("/{address_id}")
async def delete_address(
    address_id: str,
    current_user: Usuario = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Endereco).where(Endereco.id == address_id, Endereco.usuario_id == current_user.id)
    )
    addr = result.scalar_one_or_none()
    if not addr:
        return error_response("NOT_FOUND", "Endereço não encontrado", status_code=404)

    await db.delete(addr)
    await db.commit()
    return success_response({"message": "Endereço removido com sucesso"})
