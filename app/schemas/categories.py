from pydantic import BaseModel, field_validator


def _validar_nome(valor: str) -> str:
    nome = " ".join(valor.split())
    if not nome:
        raise ValueError("Informe o nome da categoria")
    if len(nome) > 60:
        raise ValueError("O nome da categoria deve ter no máximo 60 caracteres")
    if "," in nome:
        raise ValueError("O nome da categoria não pode conter vírgula")
    return nome


class CategoryCreate(BaseModel):
    nome: str

    @field_validator("nome")
    @classmethod
    def validar_nome(cls, valor: str) -> str:
        return _validar_nome(valor)


class CategoryUpdate(BaseModel):
    nome: str

    @field_validator("nome")
    @classmethod
    def validar_nome(cls, valor: str) -> str:
        return _validar_nome(valor)


class CategoryResponse(BaseModel):
    id: str
    nome: str
    is_ativo: bool
