from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import settings

# Cada tarefa roda num asyncio.run() próprio; conexões do asyncpg não podem atravessar event loops,
# então o worker não usa pool: abre e fecha a conexão por sessão (e não disputa o pool da API).
_engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
WorkerSession = async_sessionmaker(_engine, class_=AsyncSession, expire_on_commit=False)
