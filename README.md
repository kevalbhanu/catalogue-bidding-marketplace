# Catalogue Bidding Marketplace

A full-stack marketplace where users browse a product catalogue, bid in live auctions and find listings through AI-powered search.

> **Status: Phase 2 (database + authentication + RBAC).** The product catalogue, auctions, bidding, cart/checkout and AI agents are **planned for later phases and are not implemented yet**.

## Technology stack

| Layer | Tech |
|-------|------|
| Frontend | React, TypeScript, Vite, Axios, React Router, TanStack Query, Lucide |
| Backend | Python 3.12, FastAPI, Uvicorn, SQLAlchemy 2 (async) + asyncpg, Alembic, Pydantic Settings |
| Database | PostgreSQL 16 + pgvector (Docker image `pgvector/pgvector:pg16`) |
| Tooling | uv (Python), npm (frontend), pytest, ruff, oxlint |
| Planned | LangGraph, Gemini (`google-genai`), Server-Sent Events (`sse-starlette`) |

## Architecture overview

A **modular monolith**: one FastAPI service, one PostgreSQL database, and a separate React SPA.
Business modules live under `backend/app/modules/` (auth, products, auctions, bidding, cart, orders) and AI code under `backend/app/ai/`. These are empty skeletons in Phase 1. All database access is asynchronous. Configuration comes from a single root `.env` file.

## Folder structure

```
catalogue-bidding-marketplace/
├── frontend/            React + TypeScript + Vite app
│   └── src/             components, layouts, pages, services, hooks, context, types, utils
├── backend/
│   ├── app/
│   │   ├── api/         routers (routes/health.py)
│   │   ├── core/        config.py (settings)
│   │   ├── db/          session.py (async engine + get_db)
│   │   ├── models/ schemas/ services/ repositories/
│   │   ├── modules/     auth, products, auctions, bidding, cart, orders (planned)
│   │   ├── ai/          agents, orchestrator, tools, providers, schemas (planned)
│   │   ├── workers/
│   │   └── main.py
│   ├── migrations/      Alembic (no migrations yet)
│   ├── tests/
│   └── pyproject.toml, uv.lock, alembic.ini
├── docs/
├── docker-compose.yml   PostgreSQL + pgvector
├── .env.example
└── README.md
```

## Prerequisites

- Python 3.12+ and [uv](https://docs.astral.sh/uv/) (`pip install uv` works too)
- Node.js 20+ and npm
- Docker Desktop (for PostgreSQL)

## Setup

```powershell
# 1. Environment file (never overwrite an existing one)
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
# Bash: [ -f .env ] || cp .env.example .env

# 2. Backend dependencies
cd backend
uv sync

# 3. Frontend dependencies
cd ../frontend
npm install
Copy-Item .env.example .env   # optional; the default API URL is the same
```

## Environment configuration

The backend and Docker Compose both read the **root** `.env` (never committed). Key variables:

| Variable | Purpose |
|----------|---------|
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | Database container credentials. Set your own password. |
| `DATABASE_URL` | `postgresql+asyncpg://user:password@localhost:5432/db`. Keep the password in sync with `POSTGRES_PASSWORD`. |
| `APP_NAME`, `DEBUG` | App title / debug mode |
| `CORS_ORIGINS` | JSON list of allowed frontend origins |
| `LLM_PROVIDER`, `LLM_MODEL`, `EMBEDDING_PROVIDER`, `EMBEDDING_MODEL`, `GEMINI_API_KEY` | AI settings (unused until a later phase) |
| `JWT_SECRET_KEY` | **Required**, at least 32 characters. Generate: `python -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `JWT_ACCESS_TOKEN_EXPIRE_MINUTES` | Token and cookie lifetime (default 30) |
| `COOKIE_SECURE` | `true` in production (HTTPS). Default `false` for local HTTP |
| `COOKIE_SAMESITE` | `lax` (default), `strict` or `none`. `none` requires `COOKIE_SECURE=true` |
| `COOKIE_DOMAIN` | Optional cookie domain; leave empty for host-only cookies |
| `TEST_DATABASE_URL` | URL of the separate test database; its name must end in `_test` |

Frontend: `VITE_API_BASE_URL` (default `http://localhost:8000/api`).

> The Postgres password is fixed when the data volume is first created. If you change `POSTGRES_PASSWORD` afterwards, the existing volume keeps the old one.

## Start PostgreSQL

```powershell
docker compose up -d db
docker compose ps        # STATUS should become "healthy"
```

## Database migrations

```powershell
cd backend
uv run alembic current          # show the applied revision
uv run alembic upgrade head     # apply migrations (creates tables, seeds roles, enables pgvector)
uv run alembic downgrade -1     # revert the last migration (destructive: drops its tables)
uv run alembic revision --autogenerate -m "describe change"   # after changing models
```

## Run the backend

```powershell
cd backend
uv run uvicorn app.main:app --reload --port 8000
```

- API root: <http://localhost:8000/>
- Health check: <http://localhost:8000/api/health> (200 when PostgreSQL is reachable, 503 otherwise)
- **API docs: <http://localhost:8000/docs>**

## Run the frontend

```powershell
cd frontend
npm run dev     # http://localhost:5173
```

The landing page shows the API connection status (Connected / Disconnected / Checking), polled every 30 seconds.

## Authentication and roles

**Schema:** `users` (UUID id, unique lowercase email, Argon2 `hashed_password`, `is_active`, `token_version`, timestamps), `roles` (`BUYER`, `SELLER`, `ADMIN`) and `user_roles` (composite PK, cascading FKs). A user can hold several roles; every registration gets `BUYER`, and `SELLER`/`ADMIN` can only be granted by trusted backend code. See [docs/architecture.md](docs/architecture.md).

**Flow:** register → login sets an HttpOnly `access_token` JWT cookie (HS256; claims `sub`, `exp`, `iat`, `jti`, `ver`) plus a readable `csrf_token` cookie → authenticated calls send cookies automatically → logout increments `token_version`, invalidating all earlier tokens.

**Passwords:** Argon2id via `pwdlib`; hashes are never returned or logged. **Authorization:** `require_roles("ADMIN")` FastAPI dependency (401 if unauthenticated, 403 if no listed role is held).

**CSRF:** state-changing authenticated requests (currently logout) must send the `X-CSRF-Token` header equal to the `csrf_token` cookie. The token is HMAC-signed, bound to the session's JWT `jti` and expires with it. Login sets it; `GET /api/auth/csrf` (needs auth) re-issues it.

| Method | Path | Success | Purpose |
|---|---|---|---|
| POST | `/api/auth/register` | 201 | Create account (BUYER); 409 duplicate email; 422 invalid input |
| POST | `/api/auth/login` | 200 | Set auth cookies; 401 on any failure |
| GET | `/api/auth/csrf` | 200 | Return/issue the CSRF token |
| POST | `/api/auth/logout` | 200 | Invalidate tokens, clear cookies (needs auth + CSRF) |
| GET | `/api/auth/me` | 200 | Current user and roles (401 if unauthenticated) |

**Try it in Swagger** (<http://localhost:8000/docs>): 1) `POST /api/auth/register`, 2) `POST /api/auth/login` (the browser stores the cookies), 3) `GET /api/auth/me`. For logout, call `GET /api/auth/csrf`, then in `POST /api/auth/logout` add the header `X-CSRF-Token` with that value (Swagger lists `X-CSRF-Token` as a parameter of that endpoint; the `csrf_token` cookie is sent by the browser).

## Test database setup

Tests run against real PostgreSQL in a separate database so development data is never touched. Create it once (safe, non-destructive):

```powershell
docker exec marketplace-db psql -U marketplace -d postgres -c "CREATE DATABASE marketplace_test"
```

Set `TEST_DATABASE_URL` in `.env` (see `.env.example`). The test run migrates that database automatically and aborts if the URL does not end in `_test` or equals `DATABASE_URL`.

## Tests and linting

```powershell
# Backend (needs PostgreSQL running and the marketplace_test database)
cd backend
uv run pytest -v
uv run ruff check .

# Frontend
cd frontend
npm run lint
npm run build
```

## Current implementation status

Done (Phase 1): project structure, FastAPI app with `/` and `/api/health`, async SQLAlchemy session, Docker Compose PostgreSQL + pgvector, React landing page with API status.

Done (Phase 2): users/roles/user_roles schema and initial migration, role seeding, pgvector extension, registration, login, logout, `/me`, JWT HttpOnly cookie auth, CSRF protection for logout, `require_roles` authorization, PostgreSQL integration tests, frontend auth API service (no UI yet).

Not implemented yet: login/registration UI, product catalogue, auctions, real-time bidding, cart and checkout, AI search and listing generation, LangGraph agents, SSE, admin role management, rate limiting, email verification and password reset.
