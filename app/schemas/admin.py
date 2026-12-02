from datetime import datetime
from enum import Enum
from typing import List, Optional

from pydantic import BaseModel, EmailStr, Field, model_validator


# Toda ação de escrita do admin exige uma justificativa, que vai para o log de auditoria.
Motivo = Field(..., min_length=3, max_length=1000)


class ActivateUserRequest(BaseModel):
    is_ativo: bool
    motivo: Optional[str] = Field(None, max_length=1000)


class AdminMetricsResponse(BaseModel):
    usuarios_ativos: int
    os_ultimo_mes: int
    volume_financeiro_mes: float
    taxa_conclusao: float
    disputas_abertas: int
    kyc_pendentes: int


# --- Usuários e prestadores ---

class TipoUsuarioEnum(str, Enum):
    CLIENTE = "CLIENTE"
    PRESTADOR = "PRESTADOR"
    AMBOS = "AMBOS"


class AdminUserUpdate(BaseModel):
    nome: Optional[str] = Field(None, min_length=2, max_length=255)
    email: Optional[EmailStr] = None
    telefone: Optional[str] = Field(None, max_length=20)
    cpf: Optional[str] = Field(None, pattern=r"^\d{11}$")
    tipo_usuario: Optional[TipoUsuarioEnum] = None
    motivo: str = Motivo


class AdminReasonRequest(BaseModel):
    motivo: str = Motivo


class ProviderStatusRequest(BaseModel):
    is_ativo: bool
    motivo: str = Motivo


# --- Ordens de serviço ---

class AdminOrderStatusEnum(str, Enum):
    # FINALIZADO, CANCELADO e EM_DISPUTA têm efeito financeiro e só mudam pelas rotas dedicadas.
    AGUARDANDO_AGENDAMENTO = "AGUARDANDO_AGENDAMENTO"
    AGUARDANDO_PAGAMENTO = "AGUARDANDO_PAGAMENTO"
    PAGAMENTO_CONFIRMADO = "PAGAMENTO_CONFIRMADO"
    AGENDADO = "AGENDADO"
    EM_ANDAMENTO = "EM_ANDAMENTO"
    CONCLUIDO = "CONCLUIDO"


class AdminOrderStatusUpdate(BaseModel):
    status: AdminOrderStatusEnum
    motivo: str = Motivo


class AdminOrderSchedule(BaseModel):
    data_agendada: datetime
    motivo: str = Motivo


class DestinoReembolsoEnum(str, Enum):
    GATEWAY = "GATEWAY"    # estorna no meio de pagamento original (Stripe/Mercado Pago)
    CARTEIRA = "CARTEIRA"  # credita na carteira Workin do cliente


class AdminOrderCancel(BaseModel):
    percentual_reembolso: float = Field(100, ge=0, le=100)
    destino_reembolso: DestinoReembolsoEnum = DestinoReembolsoEnum.GATEWAY
    motivo: str = Motivo


class AdminOrderRefund(BaseModel):
    percentual_reembolso: float = Field(..., gt=0, le=100)
    destino_reembolso: DestinoReembolsoEnum = DestinoReembolsoEnum.GATEWAY
    motivo: str = Motivo


# --- Carteira ---

class AjusteTipoEnum(str, Enum):
    CREDITO = "CREDITO"
    DEBITO = "DEBITO"


class WalletAdjustmentRequest(BaseModel):
    tipo: AjusteTipoEnum
    valor: float = Field(..., gt=0, le=1_000_000)
    motivo: str = Motivo


# --- Saques ---

class WithdrawalCompleteRequest(BaseModel):
    codigo_transferencia: str = Field(..., min_length=1, max_length=255)
    motivo: Optional[str] = Field(None, max_length=1000)


class WithdrawalRejectStatusEnum(str, Enum):
    FALHOU = "FALHOU"
    CANCELADO = "CANCELADO"


class WithdrawalRejectRequest(BaseModel):
    status: WithdrawalRejectStatusEnum = WithdrawalRejectStatusEnum.CANCELADO
    motivo: str = Motivo


class BankAccountBlockRequest(BaseModel):
    is_bloqueada: bool
    motivo: str = Motivo


# --- Disputas e chat ---

class DisputeAssignRequest(BaseModel):
    responsavel_id: Optional[str] = None  # padrão: o próprio admin


class AdminMessageRequest(BaseModel):
    mensagem: str = Field(..., min_length=1, max_length=4000)


# --- Denúncias e moderação ---

class ReportDecisionEnum(str, Enum):
    PROCEDENTE = "PROCEDENTE"
    IMPROCEDENTE = "IMPROCEDENTE"


class ReportResolveRequest(BaseModel):
    decisao: ReportDecisionEnum
    observacao: Optional[str] = Field(None, max_length=2000)
    suspender_prestador: bool = False

    @model_validator(mode="after")
    def _suspensao_exige_procedencia(self):
        if self.suspender_prestador and self.decisao != ReportDecisionEnum.PROCEDENTE:
            raise ValueError("Só é possível suspender o prestador em denúncia procedente")
        return self


class ServiceStatusRequest(BaseModel):
    is_ativo: bool
    motivo: str = Motivo


# --- Comunicação ---

class AdminNotificationRequest(BaseModel):
    titulo: str = Field(..., min_length=1, max_length=255)
    corpo: Optional[str] = Field(None, max_length=4000)
    usuario_ids: Optional[List[str]] = Field(None, max_length=1000)
    broadcast: bool = False

    @model_validator(mode="after")
    def _destinatarios(self):
        if self.broadcast == bool(self.usuario_ids):
            raise ValueError("Informe usuario_ids ou broadcast=true (apenas um dos dois)")
        return self


# --- Moderação de fotos (perfil e capa) ---

class PhotoReviewApproveRequest(BaseModel):
    motivo: Optional[str] = Field(None, max_length=1000)


class PhotoReviewRejectRequest(BaseModel):
    # Vai para o usuário na notificação: diga o que a foto viola.
    motivo: str = Motivo
