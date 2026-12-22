# Catalogue Bidding Marketplace

A full-stack marketplace where users browse a product catalogue, bid in live auctions and find listings through AI-powered search.

> **Status: Phase 1 (project foundation) only.** Authentication, catalogue, auctions, bidding, cart/checkout and AI agents are **planned for later phases and are not implemented yet**.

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

Frontend: `VITE_API_BASE_URL` (default `http://localhost:8000/api`).

> The Postgres password is fixed when the data volume is first created. If you change `POSTGRES_PASSWORD` afterwards, the existing volume keeps the old one.

## Start PostgreSQL

```powershell
docker compose up -d db
docker compose ps        # STATUS should become "healthy"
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

## Tests and linting

```powershell
# Backend (tests mock the database; no PostgreSQL needed)
cd backend
uv run pytest -v
uv run ruff check .

# Frontend
cd frontend
npm run lint
npm run build
```

## Current implementation status

Done (Phase 1): project structure, FastAPI app with `/` and `/api/health`, async SQLAlchemy session, Alembic scaffold, Docker Compose PostgreSQL + pgvector, React landing page with API status, backend tests.

Not implemented yet: authentication and roles, product catalogue, auctions, real-time bidding, cart and checkout, AI search and listing generation, LangGraph agents, SSE, database models and migrations.
