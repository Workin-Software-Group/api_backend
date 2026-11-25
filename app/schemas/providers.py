from pydantic import BaseModel
from typing import List, Optional
from decimal import Decimal


class UpdateProviderRequest(BaseModel):
    descricao: Optional[str] = None
    is_ativo: Optional[bool] = None
    categoria_ids: Optional[List[str]] = None
    # Vazio remove a capa. Ausente mantém a atual.
    foto_capa: Optional[str] = None


class ProviderResponse(BaseModel):
    id: str
    descricao: Optional[str]
    avaliacao: Decimal
    total_avaliacoes: int
    total_servicos: int
    taxa_cancelamento: Decimal
    tempo_resposta_minutos: int
    is_ativo: bool
