from pydantic import BaseModel
from typing import Optional
from decimal import Decimal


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
