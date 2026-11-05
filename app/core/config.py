from pydantic import model_validator
from pydantic_settings import BaseSettings
from typing import List, Optional


DEFAULT_JWT_SECRET = "change-me-in-production"


class Settings(BaseSettings):
    # "production" bloqueia recursos de teste (ex.: simulação de pagamento).
    ENVIRONMENT: str = "development"

    DATABASE_URL: str
    REDIS_URL: str = "redis://localhost:6379/0"
    REDIS_PASSWORD: Optional[str] = None

    JWT_SECRET: str = DEFAULT_JWT_SECRET
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    REFRESH_TOKEN_EXPIRE_DAYS: int = 30

    # Tentativas erradas de login antes do bloqueio temporário, por conta e por IP.
    LOGIN_MAX_ATTEMPTS: int = 5
    LOGIN_MAX_ATTEMPTS_PER_IP: int = 30
    LOGIN_LOCK_MINUTES: int = 15

    # Taxa paga pelo cliente sobre o valor do serviço; o prestador recebe 100% do valor acordado.
    # A tarifa do Mercado Pago sai desta taxa.
    CLIENT_FEE_PERCENT: float = 2.5
    PIX_EXPIRATION_MINUTES: int = 30
    # Dias após a conclusão do serviço para liberar o pagamento ao prestador sem aprovação do cliente.
    AUTO_RELEASE_DAYS: int = 5
    # Lembrete ao cliente que não pagou, antes da data agendada; na data, a OS é cancelada.
    PAYMENT_REMINDER_HOURS: int = 24

    # Storage — opcional em dev
    AWS_ACCESS_KEY_ID: str = ""
    AWS_SECRET_ACCESS_KEY: str = ""
    AWS_BUCKET_NAME: str = "workin-media"
    AWS_REGION: str = "auto"
    STORAGE_DOMAIN: str = "http://localhost:8000"

    # Supabase Storage (uploads de portfólio e KYC)
    SUPABASE_URL: str = ""
    SUPABASE_SERVICE_ROLE_KEY: str = ""

    # E-mail via Resend
    RESEND_API_KEY: str = ""
    EMAIL_FROM: str = "noreply@appworkin.com.br"
    EMAIL_FROM_NAME: str = "Workin"
    APP_URL: str = "http://localhost:3000"
    BACKEND_URL: str = "http://localhost:8000"

    # Mercado Pago (Pix)
    MERCADOPAGO_ACCESS_TOKEN: str = ""
    MERCADOPAGO_PUBLIC_KEY: str = ""
    MERCADOPAGO_WEBHOOK_SECRET: str = ""
    # Janela aceita entre o "ts" assinado do webhook e o relógio do servidor.
    MERCADOPAGO_WEBHOOK_TOLERANCE_SECONDS: int = 900
    # Só para desenvolvimento: gera Pix falso e permite aprovar sem o gateway.
    PAYMENT_SIMULATION_ENABLED: bool = False

    # Fila (Celery). Vazio usa REDIS_URL.
    CELERY_BROKER_URL: str = ""

    # Quem recebe os alertas operacionais (worker parado, pagamento com problema), separados por vírgula.
    ALERT_EMAILS: str = ""

    # Push (Firebase Cloud Messaging). Ambos vazios = push desligado.
    # FILE: caminho do JSON da service account; JSON: o conteúdo (para deploy sem arquivo).
    FIREBASE_CREDENTIALS_FILE: str = ""
    FIREBASE_CREDENTIALS_JSON: str = ""

    GOOGLE_CLIENT_ID: str = ""

    SEARCHIA_API_KEY: str = ""
    SEARCHIA_BASE_URL: str = "http://localhost:8001"
    SEARCHIA_TIMEOUT_SECONDS: float = 60.0

    CORS_ORIGINS: List[str] = ["http://localhost:3000"]

    MAX_SERVICES_PER_PROVIDER: int = 50
    MAX_PORTFOLIO_MEDIA: int = 30
    MAX_OPEN_REQUESTS: int = 5
    MAX_REQUEST_PHOTOS: int = 5
    MAX_NEGOTIATION_ROUNDS: int = 10
    MIN_WITHDRAWAL_AMOUNT: float = 20.0
    MAX_WITHDRAWAL_AMOUNT: float = 50000.0
    DAILY_WITHDRAWAL_LIMIT: float = 100000.0
    # Prazo informado ao prestador para o saque, que hoje é pago manualmente.
    WITHDRAWAL_SLA_BUSINESS_DAYS: int = 2
    # Carência para sacar depois de trocar a chave Pix.
    PIX_KEY_HOLD_HOURS: int = 24

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8", "extra": "ignore"}

    @model_validator(mode="after")
    def _bloqueia_configuracao_insegura_em_producao(self):
        if self.ENVIRONMENT == "production" and self.PAYMENT_SIMULATION_ENABLED:
            raise ValueError("PAYMENT_SIMULATION_ENABLED não pode ser usado com ENVIRONMENT=production")
        if self.ENVIRONMENT == "production" and self.JWT_SECRET == DEFAULT_JWT_SECRET:
            raise ValueError("Defina um JWT_SECRET próprio: com o valor padrão qualquer um forja um login")
        return self

    @property
    def alert_recipients(self) -> List[str]:
        return [email.strip() for email in self.ALERT_EMAILS.split(",") if email.strip()]

    @property
    def celery_broker_url(self) -> str:
        return self.CELERY_BROKER_URL or self.REDIS_URL


settings = Settings()
