from pydantic_settings import BaseSettings
from typing import List, Optional


class Settings(BaseSettings):
    DATABASE_URL: str
    REDIS_URL: str = "redis://localhost:6379/0"
    REDIS_PASSWORD: Optional[str] = None

    JWT_SECRET: str = "change-me-in-production"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    REFRESH_TOKEN_EXPIRE_DAYS: int = 30

    PLATFORM_FEE_PERCENT: float = 15.0

    # Storage — opcional em dev
    AWS_ACCESS_KEY_ID: str = ""
    AWS_SECRET_ACCESS_KEY: str = ""
    AWS_BUCKET_NAME: str = "workin-media"
    AWS_REGION: str = "auto"
    STORAGE_DOMAIN: str = "http://localhost:8000"

    # E-mail (Resend — https://resend.com)
    RESEND_API_KEY: str = ""
    EMAIL_FROM: str = "noreply@workin.com.br"
    APP_URL: str = "http://localhost:3000"   # URL do app Flutter/Web (deep link de reset)

    # Gateways — opcional em dev
    STRIPE_SECRET_KEY: str = ""
    MERCADOPAGO_ACCESS_TOKEN: str = ""
    PAGARME_API_KEY: str = ""
    PAYMENT_WEBHOOK_SECRET: str = ""
    SEARCHIA_API_KEY: Optional[str] = None

    GOOGLE_CLIENT_ID: str = ""

    CORS_ORIGINS: List[str] = ["http://localhost:3000"]

    MAX_SERVICES_PER_PROVIDER: int = 50
    MAX_PORTFOLIO_MEDIA: int = 30
    MAX_OPEN_REQUESTS: int = 5
    MAX_NEGOTIATION_ROUNDS: int = 10
    MIN_WITHDRAWAL_AMOUNT: float = 20.0
    MAX_WITHDRAWAL_AMOUNT: float = 50000.0
    DAILY_WITHDRAWAL_LIMIT: float = 100000.0

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8", "extra": "ignore"}


settings = Settings()
