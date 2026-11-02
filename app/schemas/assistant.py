from pydantic import BaseModel, Field


class AssistantChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    session_id: str = Field(
        min_length=1,
        max_length=200,
        pattern=r"^[A-Za-z0-9._:-]+$",
    )
    estado: str | None = Field(default=None, max_length=50)
    cidade: str | None = Field(default=None, max_length=100)

    model_config = {"str_strip_whitespace": True}


class AssistantRequestDraftRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    categories: list[str] = Field(default_factory=list, max_length=100)

    model_config = {"str_strip_whitespace": True}
