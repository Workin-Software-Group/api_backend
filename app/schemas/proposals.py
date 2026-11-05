from pydantic import BaseModel, Field
from typing import Optional
from decimal import Decimal


class ProposalCreate(BaseModel):
    solicitacao_id: str
    valor: Decimal = Field(gt=0, max_digits=10, decimal_places=2)
    prazo_dias: int
    mensagem: str


class CounterProposalCreate(BaseModel):
    valor: Decimal = Field(gt=0, max_digits=10, decimal_places=2)
    prazo_dias: Optional[int] = None
    mensagem: str


class ProposalResponse(BaseModel):
    id: str
    solicitacao_id: str
    prestador_id: str
    proposta_pai_id: Optional[str]
    rodada_negociacao: int
    valor: Decimal
    prazo_dias: int
    mensagem: str
    status: str
    criado_em: str
