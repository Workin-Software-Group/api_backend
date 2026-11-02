from pydantic import BaseModel, Field


class SearchContextRequest(BaseModel):
    message: str = Field(min_length=1)
    estado: str | None = None
    cidade: str | None = None


class ConversationMessageRequest(BaseModel):
    role: str = Field(pattern="^(user|assistant|system)$")
    content: str = Field(min_length=1)
