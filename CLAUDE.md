# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

Workin API — backend of a services marketplace connecting clients to service providers, with negotiation, escrow payments, real-time chat, and an admin panel. Stack: FastAPI, Python 3.12, PostgreSQL (Supabase) via async SQLAlchemy, Redis, Docker, Nginx.

There is no automated test suite in this repo — verify changes by running the app locally and exercising endpoints via `/docs`, or by direct reasoning about the SQLAlchemy/Pydantic code.

## Commands

```bash
# Run locally (needs Redis + DATABASE_URL pointed at Supabase or local Postgres)
uvicorn app.main:app --reload --port 8000

# Docker dev (API + Redis, hot-reload)
docker compose -f docker-compose.dev.yml up --build

# Migrations
alembic revision --autogenerate -m "descricao"
alembic upgrade head
alembic downgrade -1
alembic current

# Inside a running container
docker compose exec api alembic upgrade head
docker compose exec api bash
```

API docs at `http://localhost:8000/docs` when running.

## Architecture

- `app/main.py` — FastAPI app entrypoint; every router is registered here with its own `/api/v1/...` prefix. When adding a new resource, create router + schema modules and wire the router here.
- `app/core/` — cross-cutting infra:
  - `config.py` — single `Settings` (pydantic-settings) object reading `.env`; add new env-driven config here.
  - `database.py` — async SQLAlchemy engine/session (`get_db` dependency), declarative `Base`.
  - `security.py` — JWT encode/decode, bcrypt hashing.
  - `dependencies.py` — `get_current_user` / `get_current_admin` FastAPI dependencies; also owns the Redis client and the JWT blacklist (`blacklist_token`, `is_token_blacklisted`) used for logout/revocation.
  - `responses.py` — `success_response`/`error_response` helpers and `AppError` (an `HTTPException` subclass) that produce the standard envelope below. The global exception handler in `main.py` also normalizes any unhandled exception into this shape.
  - `email/` — Resend-based transactional email (`service.py` has one function per email type, `client.py` wraps the `resend` SDK, `templates/` has the Jinja2 HTML templates).
- `app/models/models.py` — **all** SQLAlchemy models live in this one file (users, providers, services, requests, proposals, orders, chat, reviews, transactions, wallet, withdrawals, bank accounts, schedule, disputes, KYC/`Verificacao`, notifications, activity log, `Conversation`, `Payment`). There is no per-domain model split — read this file to understand relationships before adding fields.
- `app/schemas/` — Pydantic request/response schemas, one file per domain, matching the router of the same name.
- `app/routers/` — one file per domain, matching the module table in README.md section 2. `ia.py` and `payments.py` exist but predate the last README refresh — treat README's module table as mostly-but-not-fully authoritative and check `main.py`'s router list as ground truth.
- `app/services/payment.py` — `PaymentService`, orchestrates MercadoPago order creation and webhook processing against the `Payment` model.
- `app/integrations/mercadopago/` — `client.py` (MercadoPago API wrapper) and `signature.py` (webhook signature verification). This is the newest integration in the codebase (see recent commit `integracao-mercadopago`); `transactions.py`/`wallet.py` still model the original generic escrow flow described in the README, while `payments.py`/`payment.py`/`mercadopago/` are the concrete gateway implementation being built on top of it — check both when touching payment flow.

### API response contract

All endpoints return one of two envelope shapes (built via `app/core/responses.py`):

```json
// success
{ "data": {...}, "meta": {"next_cursor": "...", "has_more": true} }
// error
{ "error": {"code": "PROPOSAL_ALREADY_SENT", "message": "...", "field": "solicitacao_id"} }
```

`meta` only appears on paginated list endpoints (cursor-based, via `?limit=&cursor=` where cursor is a timestamp). `field` only appears for field-level validation errors. Raise `AppError(status_code, code, message, field=None)` from `app.core.responses` rather than a bare `HTTPException` to stay inside this contract.

### Auth

JWT Bearer tokens (`python-jose`), access token 1h / refresh token 30 days. Logout blacklists the refresh token in Redis (`app/core/dependencies.py`). `Usuario.tipo_usuario` is `CLIENTE`/`PRESTADOR`/`AMBOS`; `is_admin` is a separate boolean grantable only at the DB level, never via the API — `get_current_admin` gates admin-only routers.

### Domain flows worth knowing before touching business logic

- **Proposals/negotiation**: a `Proposta` can go through up to `MAX_NEGOTIATION_ROUNDS` (10, in `config.py`) rounds of counter-offer before accept/reject. Accepting creates an `OrdemServico` automatically.
- **Escrow/payments**: platform fee is `PLATFORM_FEE_PERCENT` (15% default, in `config.py`); provider payout = `total * (1 - fee)`. Funds are held (`RETIDO`) until client approval, a 5-day auto-release timeout, or a dispute resolution (`FAVOR_PRESTADOR` releases to provider, `FAVOR_CLIENTE` refunds client).
- **Chat**: REST + WebSocket under `/api/v1` (see `chats.py`); an anti-fraud regex scanner blocks PIX keys, bank details, and external links in messages.
- **KYC**: required (`Verificacao` model) before a provider can send proposals or withdraw funds.

Numeric business limits (negotiation rounds, open requests, portfolio size, withdrawal min/max, daily withdrawal cap) are centralized in `app/core/config.py::Settings` — check there before hardcoding a limit elsewhere.
