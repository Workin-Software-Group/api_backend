from pydantic import BaseModel
from typing import Optional


class ReviewCreate(BaseModel):
    ordem_servico_id: str
    nota: int
    comentario: Optional[str] = None


class ReviewResponse(BaseModel):
    id: str
    nota: int
    comentario: Optional[str]
    tipo_avaliacao: str
    criado_em: str
