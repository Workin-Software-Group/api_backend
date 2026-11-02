from pydantic import BaseModel


class CreatePixRequest(BaseModel):
    # O valor vem sempre da OS no servidor; o app nunca informa quanto cobrar.
    ordem_servico_id: str
