from pydantic import BaseModel
from typing import Optional
from decimal import Decimal


class ProposalCreate(BaseModel):
    solicitacao_id: str
    valor: Decimal
    prazo_dias: int
    mensagem: str


class CounterProposalCreate(BaseModel):
    valor: Decimal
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
