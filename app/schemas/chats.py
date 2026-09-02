from pydantic import BaseModel, Field
from typing import Optional


class SendMessageRequest(BaseModel):
    mensagem: str = Field(min_length=1, max_length=4_000)


class MessageResponse(BaseModel):
    id: str
    remetente_id: str
    mensagem: str
    visualizada: bool
    criado_em: str


class ChatResponse(BaseModel):
    id: str
    ordem_servico_id: str
    criado_em: str
