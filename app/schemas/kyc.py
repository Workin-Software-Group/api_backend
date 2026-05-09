from pydantic import BaseModel
from typing import Optional


class KYCSubmit(BaseModel):
    documento_url: str
    selfie_url: str


class KYCStatusResponse(BaseModel):
    status: str
    criado_em: Optional[str]


class KYCReject(BaseModel):
    motivo: str
