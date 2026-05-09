from pydantic import BaseModel
from typing import Optional
from enum import Enum


class TipoConta(str, Enum):
    CORRENTE = "CORRENTE"
    POUPANCA = "POUPANCA"
    PIX = "PIX"


class BankAccountCreate(BaseModel):
    banco: str
    agencia: str
    conta: str
    digito: Optional[str] = None
    tipo_conta: TipoConta
    chave_pix: Optional[str] = None
    titular: str
    cpf_cnpj: str
    is_principal: Optional[bool] = False


class BankAccountResponse(BaseModel):
    id: str
    banco: str
    agencia: str
    conta: str
    tipo_conta: str
    titular: str
    is_principal: bool
    is_verificada: bool
