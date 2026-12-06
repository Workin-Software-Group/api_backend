import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from app.core.config import settings
from app.services import alerts
from app.services.chat_realtime import manager as chat_manager
from app.routers import (
    auth, users, addresses, providers, categories, services,
    portfolio, requests, proposals, orders, chats, reviews,
    transactions, wallet, withdrawals, bank_accounts, schedule,
    disputes, kyc, notifications, admin, ia, assistant, payments, reports,
    locations, certificados,
)

@asynccontextmanager
async def lifespan(_: FastAPI):
    vigia = asyncio.create_task(alerts.watch_worker())
    yield
    vigia.cancel()
    chat_manager.stop()


app = FastAPI(
    lifespan=lifespan,
    title="Workin API",
    version="1.0.0",
    description="API da plataforma Workin de serviços",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    # AppError e os HTTPException das dependências de auth saem no envelope {"error": {...}}.
    if isinstance(exc.detail, dict):
        error = {k: v for k, v in exc.detail.items() if v is not None}
    else:
        error = {"code": "ERROR", "message": str(exc.detail)}
    return JSONResponse(status_code=exc.status_code, content={"error": error}, headers=exc.headers)


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    # Mesmo formato padrão do FastAPI, sem ecoar o valor enviado: ele pode ser uma senha ou um NaN,
    # que não vira JSON e derrubaria a resposta.
    detail = [{"type": e["type"], "loc": e["loc"], "msg": e["msg"]} for e in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": detail})


@app.exception_handler(Exception)
async def generic_exception_handler(request: Request, exc: Exception):
    if hasattr(exc, "detail") and isinstance(exc.detail, dict):
        return JSONResponse(status_code=exc.status_code, content={"error": exc.detail})
    if hasattr(exc, "status_code"):
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": "ERROR", "message": str(exc.detail)}},
        )
    return JSONResponse(
        status_code=500,
        content={"error": {"code": "INTERNAL_ERROR", "message": "Erro interno do servidor"}},
    )


app.include_router(auth.router, prefix="/api/v1/auth", tags=["Auth"])
app.include_router(users.router, prefix="/api/v1/users", tags=["Usuários"])
app.include_router(addresses.router, prefix="/api/v1/addresses", tags=["Endereços"])
app.include_router(providers.router, prefix="/api/v1/providers", tags=["Prestadores"])
app.include_router(categories.router, prefix="/api/v1/categories", tags=["Categorias"])
app.include_router(services.router, prefix="/api/v1/services", tags=["Serviços"])
app.include_router(portfolio.router, prefix="/api/v1", tags=["Portfólio"])
app.include_router(requests.router, prefix="/api/v1/requests", tags=["Solicitações"])
app.include_router(proposals.router, prefix="/api/v1/proposals", tags=["Propostas"])
app.include_router(orders.router, prefix="/api/v1/orders", tags=["Ordens de Serviço"])
app.include_router(chats.router, prefix="/api/v1", tags=["Chat"])
app.include_router(reviews.router, prefix="/api/v1/reviews", tags=["Avaliações"])
app.include_router(transactions.router, prefix="/api/v1/transactions", tags=["Financeiro"])
app.include_router(payments.router, prefix="/api/v1/payments", tags=["Pagamentos"])
app.include_router(wallet.router, prefix="/api/v1/wallet", tags=["Carteira"])
app.include_router(withdrawals.router, prefix="/api/v1/withdrawals", tags=["Saques"])
app.include_router(bank_accounts.router, prefix="/api/v1/bank-accounts", tags=["Contas Bancárias"])
app.include_router(schedule.router, prefix="/api/v1/schedule", tags=["Agenda"])
app.include_router(disputes.router, prefix="/api/v1/disputes", tags=["Disputas"])
app.include_router(kyc.router, prefix="/api/v1/kyc", tags=["KYC"])
app.include_router(certificados.router, prefix="/api/v1/certificados", tags=["Certificados"])
app.include_router(notifications.router, prefix="/api/v1/notifications", tags=["Notificações"])
app.include_router(admin.router, prefix="/api/v1/admin", tags=["Admin"])
app.include_router(ia.router, prefix="/api/v1/ia", tags=["IA"])
app.include_router(assistant.router, prefix="/api/v1/assistant", tags=["Assistente IA"])
app.include_router(reports.router, prefix="/api/v1/reports", tags=["Denúncias"])
app.include_router(locations.router, prefix="/api/v1/locations", tags=["Localidades"])

_capas = Path(__file__).resolve().parent / "static" / "capas"
if _capas.is_dir():
    app.mount("/capas", StaticFiles(directory=_capas), name="capas")


@app.get("/health", tags=["Health"])
async def health_check():
    return {"status": "ok"}


@app.get("/health/worker", tags=["Health"])
async def worker_health_check():
    """Para monitor externo. Separada de /health para o container da API não depender do worker."""
    problema = await asyncio.to_thread(alerts.worker_problem)
    if problema:
        return JSONResponse(status_code=503, content={"status": "error"})
    return {"status": "ok"}
