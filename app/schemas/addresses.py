from pydantic import BaseModel, Field, field_validator
from typing import Optional
from decimal import Decimal

from app.core.localizacao import gravar_estado


def _estado_em_sigla(valor: str | None) -> str | None:
    if valor is None:
        return None
    return gravar_estado(valor)


def _cidade_limpa(valor: str | None) -> str | None:
    if valor is None:
        return None
    return " ".join(valor.split())


class AddressCreate(BaseModel):
    apelido: Optional[str] = None
    rua: str
    numero: str
    bairro: str
    cidade: str
    estado: str
    cep: str
    latitude: Optional[Decimal] = None
    longitude: Optional[Decimal] = None
    is_principal: Optional[bool] = False
    raio_atuacao_km: int = Field(default=10, ge=1, le=100)

    @field_validator("estado")
    @classmethod
    def _normalizar_estado(cls, valor: str) -> str:
        return _estado_em_sigla(valor)

    @field_validator("cidade")
    @classmethod
    def _normalizar_cidade(cls, valor: str) -> str:
        return _cidade_limpa(valor) or valor.strip()


class AddressUpdate(BaseModel):
    apelido: Optional[str] = None
    rua: Optional[str] = None
    numero: Optional[str] = None
    bairro: Optional[str] = None
    cidade: Optional[str] = None
    estado: Optional[str] = None
    cep: Optional[str] = None
    latitude: Optional[Decimal] = None
    longitude: Optional[Decimal] = None
    is_principal: Optional[bool] = None
    raio_atuacao_km: Optional[int] = Field(default=None, ge=1, le=100)

    @field_validator("estado")
    @classmethod
    def _normalizar_estado(cls, valor: str | None) -> str | None:
        return _estado_em_sigla(valor)

    @field_validator("cidade")
    @classmethod
    def _normalizar_cidade(cls, valor: str | None) -> str | None:
        return _cidade_limpa(valor)


class AddressResponse(BaseModel):
    id: str
    rua: str
    numero: str
    bairro: str
    cidade: str
    estado: str
    cep: str
    latitude: Optional[Decimal]
    longitude: Optional[Decimal]
    apelido: Optional[str] = None
    is_principal: bool = False
    raio_atuacao_km: int = 10
