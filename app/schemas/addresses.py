from pydantic import BaseModel
from typing import Optional
from decimal import Decimal


class AddressCreate(BaseModel):
    rua: str
    numero: str
    bairro: str
    cidade: str
    estado: str
    cep: str
    latitude: Optional[Decimal] = None
    longitude: Optional[Decimal] = None


class AddressUpdate(BaseModel):
    rua: Optional[str] = None
    numero: Optional[str] = None
    bairro: Optional[str] = None
    cidade: Optional[str] = None
    estado: Optional[str] = None
    cep: Optional[str] = None
    latitude: Optional[Decimal] = None
    longitude: Optional[Decimal] = None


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
