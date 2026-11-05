from pydantic import BaseModel, Field
from enum import Enum


class TipoChavePix(str, Enum):
    CPF = "CPF"
    CNPJ = "CNPJ"
    EMAIL = "EMAIL"
    CELULAR = "CELULAR"
    ALEATORIA = "ALEATORIA"


class BankAccountCreate(BaseModel):
    tipo_chave: TipoChavePix
    chave: str = Field(min_length=1, max_length=140)
    titular: str = Field(min_length=3, max_length=255)
    cpf_cnpj: str = Field(min_length=11, max_length=20)
