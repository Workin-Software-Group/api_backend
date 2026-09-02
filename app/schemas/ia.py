from pydantic import BaseModel, Field


class SearchContextRequest(BaseModel):
    message: str = Field(min_length=1, max_length=1_000)


class ConversationMessageRequest(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(min_length=1, max_length=4_000)
