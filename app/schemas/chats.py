from pydantic import BaseModel
from typing import Optional


class SendMessageRequest(BaseModel):
    mensagem: str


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
