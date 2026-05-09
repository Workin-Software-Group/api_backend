from pydantic import BaseModel


class CategoryCreate(BaseModel):
    nome: str


class CategoryUpdate(BaseModel):
    nome: str


class CategoryResponse(BaseModel):
    id: str
    nome: str
    is_ativo: bool
