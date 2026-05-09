from pydantic import BaseModel
from typing import Optional


class NotificationResponse(BaseModel):
    id: str
    titulo: str
    corpo: Optional[str]
    tipo: str
    lida: bool
    entidade_id: Optional[str]
    criado_em: str
