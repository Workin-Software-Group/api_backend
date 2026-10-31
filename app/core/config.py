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

    # Supabase Storage (uploads de portfólio e KYC)
    SUPABASE_URL: str = ""
    SUPABASE_SERVICE_ROLE_KEY: str = ""

    # E-mail via Resend
    RESEND_API_KEY: str = ""
    EMAIL_FROM: str = "noreply@appworkin.com.br"
    EMAIL_FROM_NAME: str = "Workin"
    APP_URL: str = "http://localhost:3000"
    BACKEND_URL: str = "http://localhost:8000"

    # Gateways — opcional em devs
    MERCADOPAGO_ACCESS_TOKEN: str = ""
    MERCADOPAGO_PUBLIC_KEY: str = ""
    MERCADOPAGO_WEBHOOK_SECRET: str = ""
    
    STRIPE_SECRET_KEY: str = ""
    STRIPE_WEBHOOK_SECRET: str = ""
    PAYMENT_SIMULATION_ENABLED: bool = False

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

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8", "extra": "ignore"}


settings = Settings()
