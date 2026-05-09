from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.core.database import get_db
from app.core.dependencies import get_current_admin
from app.models.models import Categoria, Usuario
from app.schemas.categories import CategoryCreate, CategoryUpdate
from app.core.responses import success_response, error_response

router = APIRouter()


def _cat_to_dict(c: Categoria) -> dict:
    return {"id": c.id, "nome": c.nome, "is_ativo": c.is_ativo}


@router.get("")
async def list_categories(db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Categoria).where(Categoria.is_ativo == True).order_by(Categoria.nome))
    cats = result.scalars().all()
    return success_response([_cat_to_dict(c) for c in cats])


@router.post("", status_code=201)
async def create_category(
    body: CategoryCreate,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    cat = Categoria(nome=body.nome)
    db.add(cat)
    await db.commit()
    await db.refresh(cat)
    return success_response(_cat_to_dict(cat), status_code=201)


@router.put("/{category_id}")
async def update_category(
    category_id: str,
    body: CategoryUpdate,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Categoria).where(Categoria.id == category_id))
    cat = result.scalar_one_or_none()
    if not cat:
        return error_response("NOT_FOUND", "Categoria não encontrada", status_code=404)
    cat.nome = body.nome
    await db.commit()
    await db.refresh(cat)
    return success_response(_cat_to_dict(cat))


@router.delete("/{category_id}")
async def delete_category(
    category_id: str,
    admin: Usuario = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Categoria).where(Categoria.id == category_id))
    cat = result.scalar_one_or_none()
    if not cat:
        return error_response("NOT_FOUND", "Categoria não encontrada", status_code=404)
    cat.is_ativo = False
    await db.commit()
    return success_response({"message": "Categoria desativada com sucesso"})
