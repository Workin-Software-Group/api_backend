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

# Inside the dev container (docker-compose.dev.yml mounts the code)
docker compose -f docker-compose.dev.yml exec api alembic upgrade head
docker compose -f docker-compose.dev.yml exec api bash

# Production server (~/app, service `backend`, own compose file). The image has no
# alembic/versions (.dockerignore), so `exec ... alembic` fails with "Can't locate revision".
docker compose run --rm --no-deps -v "$PWD/backend/alembic/versions:/app/alembic/versions:ro" backend alembic upgrade head

# Production deploy: --build or the containers keep the old code; restart nginx or it keeps
# the old backend IP (which may now belong to ai-service)
docker compose up -d --build --force-recreate backend worker beat && docker compose restart nginx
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
- `app/services/payment.py` — Pix via Mercado Pago (Orders API `/v1/orders`; `Payment.mp_order_id` = ORD..., `mp_payment_id` = the PAY... transaction inside it): create/reuse a charge per OS, apply gateway state (always fetched from the MP API, never trusted from the webhook body), capture into escrow, refund duplicates. Read its module docstring for the idempotency guarantees and the lock order (OS first, then payment).
- `app/integrations/mercadopago/` — `client.py` (sync httpx client for `/v1/orders` plus `parse_order` → `OrderState`; call via `run_in_threadpool`; raises `MercadoPagoError` with `.retryable`) and `signature.py` (webhook `x-signature` HMAC + timestamp window).
- `app/services/escrow.py` — custody: `hold_payment` on capture, `settle_order` to release/refund/split, `release_to_provider` for approval and auto-release.
- `app/services/alerts.py` — ops alerts by e-mail to `ALERT_EMAILS`: a watchdog in the API checks the worker heartbeat in Redis (missing = worker/beat down, different code fingerprint = stale worker image); `/health/worker` exposes the same check to external monitors.
- `app/worker/` — Celery (broker = Redis): `process_mercadopago_order` (webhook, topic `order`), `reconcile_payments` (every 5 min: confirm paid, expire, refund duplicates), `remind_and_expire_unpaid_orders` (every 15 min: reminds the client `PAYMENT_REMINDER_HOURS` before the scheduled date, cancels the OS when the date arrives unpaid) `auto_release_orders` (every 30 min), `worker_heartbeat` (every minute), `alert_payment_problems` (every 10 min) and `alert_pending_withdrawals` (every 5 min: e-mails `ALERT_EMAILS` about withdrawals still `SOLICITADO`, repeating daily until approved, since transfers are manual). Run `celery -A app.worker.celery_app worker` and a single `beat`; tasks use a NullPool engine (`app/worker/db.py`).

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
- **Order flow**: proposal accepted → OS `AGUARDANDO_AGENDAMENTO` (chat created with it) → provider schedules → `AGUARDANDO_PAGAMENTO` → client pays Pix → `AGENDADO` → `EM_ANDAMENTO` → provider marks done `CONCLUIDO` → client approves `FINALIZADO` (escrow released). `PAGAMENTO_CONFIRMADO` only exists on legacy rows.
- **Escrow/payments**: Pix only. The client pays `valor_final + CLIENT_FEE_PERCENT` (2.5%, `config.py`); the provider receives 100% of `valor_final`; the Mercado Pago fee comes out of the 2.5%. Funds are held (`Transacao` `RETIDO` + provider `saldo_bloqueado`) until client approval, the `AUTO_RELEASE_DAYS` auto-release, a cancellation (full refund incl. fee) or a dispute resolution (`FAVOR_PRESTADOR` releases to provider, `FAVOR_CLIENTE` refunds client; splits are proportional). Partial unique indexes guarantee at most one pending and one captured charge per OS. `PAYMENT_SIMULATION_ENABLED` (dev only, refused with `ENVIRONMENT=production`) fakes the Pix and exposes `POST /payments/{id}/simulate-approval`.
- **Chat**: REST + WebSocket under `/api/v1` (see `chats.py`); real-time delivery goes through Redis pub/sub (`app/services/chat_realtime.py`) because each uvicorn process only holds its own sockets; an anti-fraud regex scanner blocks PIX keys, bank details, and external links in messages.
- **KYC**: required (`Verificacao` model) before a provider can send proposals or withdraw funds.

Numeric business limits (negotiation rounds, open requests, portfolio size, withdrawal min/max, daily withdrawal cap) are centralized in `app/core/config.py::Settings` — check there before hardcoding a limit elsewhere.
