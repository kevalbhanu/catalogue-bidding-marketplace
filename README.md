# Catalogue Bidding Marketplace

A full-stack marketplace where sellers list products at a fixed price or as timed auctions and visitors browse, search, filter and sort the catalogue.

> **Implemented:** accounts and role-based access control, product catalogue (categories, listings, images, search), auctions with real-time bidding and settlement, cart, checkout and simulated payments, a Gemini-powered RAG knowledge store, and two LangGraph AI agents (buyer Search Agent, seller Listing Agent). **Not implemented:** see [Current implementation status](#current-implementation-status) and [docs/known-limitations-and-future-improvements.md](docs/known-limitations-and-future-improvements.md). Details: [docs/project-overview.md](docs/project-overview.md).

## Technology stack

| Layer | Tech |
|-------|------|
| Frontend | React, TypeScript, Vite, Axios, React Router, TanStack Query, Lucide |
| Backend | Python 3.12, FastAPI, Uvicorn, SQLAlchemy 2 (async) + asyncpg, Alembic, Pydantic Settings |
| Database | PostgreSQL 16 + pgvector (Docker image `pgvector/pgvector:pg16`) |
| Tooling | uv (Python), npm (frontend), pytest, ruff, oxlint |
| AI and realtime | Gemini via `langchain-google-genai`, LangGraph, pgvector, Server-Sent Events (`sse-starlette`) |

## Architecture overview

A **modular monolith**: one FastAPI service, one PostgreSQL database, and a separate React SPA.
Feature modules live under `backend/app/modules/` (auth, categories, products, auctions, cart, orders, ai, agents); services, repositories, models and schemas are shared layers, and AI code (providers, RAG, LangGraph agents, tools) lives in `backend/app/ai/`. All database access is asynchronous. Configuration comes from a single root `.env` file.

## Folder structure

```
catalogue-bidding-marketplace/
├── frontend/            React + TypeScript + Vite app
│   └── src/             components, layouts, pages, services, hooks, context, types, utils
├── backend/
│   ├── app/
│   │   ├── api/         health route and /api router
│   │   ├── core/        settings, security, dependencies, errors, slug
│   │   ├── db/          session, base, role seed, demo-data CLI
│   │   ├── models/ schemas/ services/ repositories/
│   │   ├── modules/     auth, categories, products, auctions, cart, orders, ai, agents
│   │   ├── ai/          agents, graph (state, PostgreSQL checkpointer), tools, providers, schemas
│   │   ├── workers/
│   │   └── main.py
│   ├── migrations/      Alembic (0001 auth ... 0006 agent checkpoints)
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
| `LLM_PROVIDER`, `LLM_MODEL`, `EMBEDDING_PROVIDER`, `EMBEDDING_MODEL`, `GEMINI_API_KEY` | AI provider and model settings (empty models use the defaults); tuning variables are listed in `.env.example` and [docs/deployment-and-configuration.md](docs/deployment-and-configuration.md) |
| `JWT_SECRET_KEY` | **Required**, at least 32 characters. Generate: `python -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `JWT_ACCESS_TOKEN_EXPIRE_MINUTES` | Token and cookie lifetime (default 30) |
| `COOKIE_SECURE` | `true` in production (HTTPS). Default `false` for local HTTP |
| `COOKIE_SAMESITE` | `lax` (default), `strict` or `none`. `none` requires `COOKIE_SECURE=true` |
| `COOKIE_DOMAIN` | Optional cookie domain; leave empty for host-only cookies |
| `AUCTION_MIN_BID_INCREMENT`, `AUCTION_ANTI_SNIPE_WINDOW_SECONDS`, `AUCTION_ANTI_SNIPE_EXTENSION_SECONDS`, `AUCTION_WORKER_INTERVAL_SECONDS` | Optional auction settings (defaults `1.00` INR, `120`, `120`, `5`). See [docs/deployment-and-configuration.md](docs/deployment-and-configuration.md) |
| `UPLOAD_DIR`, `MAX_UPLOAD_BYTES`, `MAX_IMAGES_PER_PRODUCT` | Optional. Image storage folder (default `backend/uploads`, git-ignored), size limit (5 MiB) and per-product image cap (8) |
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

> **Local-development defaults.** `DEBUG` defaults to `true`, and the interactive API documentation is served at `/docs`. These defaults suit local development and demonstrations; review them before any production deployment (set `DEBUG=false` and `COOKIE_SECURE=true` behind HTTPS, and restrict access to `/docs` at the deployment layer; the application has no setting to switch the docs off).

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

**CSRF:** state-changing authenticated requests (logout and every product, category and image write route) must send the `X-CSRF-Token` header equal to the `csrf_token` cookie. The token is HMAC-signed, bound to the session's JWT `jti` and expires with it. Login sets it; `GET /api/auth/csrf` (needs auth) re-issues it.

| Method | Path | Success | Purpose |
|---|---|---|---|
| POST | `/api/auth/register` | 201 | Create account (BUYER); 409 duplicate email; 422 invalid input |
| POST | `/api/auth/login` | 200 | Set auth cookies; 401 on any failure |
| GET | `/api/auth/csrf` | 200 | Return/issue the CSRF token |
| POST | `/api/auth/logout` | 200 | Invalidate tokens, clear cookies (needs auth + CSRF) |
| GET | `/api/auth/me` | 200 | Current user and roles (401 if unauthenticated) |

**Try it in Swagger** (<http://localhost:8000/docs>): 1) `POST /api/auth/register`, 2) `POST /api/auth/login` (the browser stores the cookies), 3) `GET /api/auth/me`. For logout, call `GET /api/auth/csrf`, then in `POST /api/auth/logout` add the header `X-CSRF-Token` with that value (Swagger lists `X-CSRF-Token` as a parameter of that endpoint; the `csrf_token` cookie is sent by the browser).

## Accounts and roles (for reviewers)

There is no default or demo login. Every account is created by registering; the extra roles are granted from the command line.

**Prerequisites:** PostgreSQL running (`docker compose up -d db`), backend dependencies installed, migrations applied (`uv run alembic upgrade head`), the root `.env` configured, and the backend and frontend running. Run every `uv run ...` command below from the `backend/` directory.

**Buyer**
1. Open <http://localhost:5173/register> and register with full name, email and password.
2. Sign in at <http://localhost:5173/login>.

Public registration always assigns the `BUYER` role and rejects any other field, so nobody can give themselves `SELLER` or `ADMIN` through the website or the API.

**Seller** (there is no separate seller registration)
1. Register a normal account as above.
2. Grant it the role, using the email you registered (the address below is an example):

```powershell
uv run python -m app.db.demo grant-role seller@example.com SELLER
```

3. Sign out and sign in again so the new role is picked up.

**Admin** (no admin account is created automatically)
1. Register another normal account.
2. Grant it the role, using that account's email (example address):

```powershell
uv run python -m app.db.demo grant-role admin@example.com ADMIN
```

3. Sign out and sign in again.

**Seed the AI knowledge (RAG).** With an admin account in place and a valid `GEMINI_API_KEY` in `.env`, load the sample documents:

```powershell
uv run python -m app.ai.seed_knowledge
```

This publishes the sample buyer guides (used by the Search Assistant for hardware and buying explanations) and the seller guidelines and policies (used by the Listing Assistant). It stops with a message if no `ADMIN` user exists.

**Roles are separate.** `grant-role` adds a role and does not remove others, but a role never implies another: the knowledge-management API (`/api/ai/*`, API only, no UI) and category administration need `ADMIN`; the Search Assistant (`/assistant`) needs `BUYER`; the Listing Assistant (`/seller/assistant`) needs `SELLER`. An admin-only account cannot use the assistants. Use three separate accounts (buyer, seller, admin) for demonstrations.

## Product catalogue

Sellers create fixed-price or auction listings (draft → active → archived), upload images (JPEG/PNG/WebP, ≤ 5 MB, max 8, stored under `backend/uploads/products`), and everyone can search, filter, sort and paginate active products. Details: [docs/api-reference.md](docs/api-reference.md), [docs/database-design.md](docs/database-design.md).

| Endpoint | Who |
|---|---|
| `GET /api/categories`, `GET /api/categories/{slug}` | public |
| `GET /api/admin/categories`, `POST/PATCH/DELETE /api/categories…` | ADMIN |
| `GET /api/products` (search, `category`, `listing_type`, `min_price`, `max_price`, `sort_by`, `sort_order`, `page`, `page_size`), `GET /api/products/{id}` | public |
| `GET /api/seller/products`, `POST /api/products`, `GET /api/products/{id}/manage`, `PATCH /api/products/{id}`, `DELETE /api/products/{id}` (archives) | SELLER (owner) / ADMIN for manage |
| `POST /api/products/{id}/images`, `PUT …/images/order`, `PUT …/images/{image_id}/primary`, `DELETE …/images/{image_id}` | SELLER (owner) / ADMIN |

Frontend routes: `/products`, `/products/:productId`, `/login`, `/register`, `/seller/products`, `/seller/products/new`, `/seller/products/:productId/edit`, `/cart`, `/checkout`, `/orders`, `/orders/:orderId`, `/assistant` (buyer Search Assistant), `/seller/assistant` (seller Listing Assistant).

**Demo data** (33 catalogue products plus 6 demo auctions with bid history, in 5 categories, deterministic IDs, no images):

```powershell
cd backend
uv run alembic upgrade head
uv run python -m app.db.demo seed                      # idempotent
uv run python -m app.db.demo reset                     # deletes ONLY the demo seller's products
uv run python -m app.db.demo grant-role you@example.com SELLER   # dev helper: make a registered user a seller
```
The demo seller and the three demo bidder accounts are disabled (nobody can log in as them); register your own account (it is a `BUYER`) to bid on the demo auctions. To try the seller area: register in the UI, run `grant-role … SELLER`, sign in again.

## Auctions

Auction listings run a complete bidding engine. All decisions (is a bid valid, who wins, is the auction settled) are made by the backend inside PostgreSQL transactions; the frontend only displays state.

* **Bids:** `POST /api/products/{id}/bids` (BUYER, CSRF). The minimum bid is the current price plus `AUCTION_MIN_BID_INCREMENT`. Competing bids serialise on a `SELECT … FOR UPDATE` row lock.
* **Anti-sniping:** a valid bid in the last `AUCTION_ANTI_SNIPE_WINDOW_SECONDS` extends the end time by `AUCTION_ANTI_SNIPE_EXTENSION_SECONDS`, in the same transaction.
* **Settlement:** a background worker (started with the application) moves auctions through `SCHEDULED → LIVE → ENDED → SETTLED`. The highest bid wins if the reserve price is met; settlement is idempotent.
* **Live updates:** `GET /api/products/{id}/auction/events` (Server-Sent Events). The product page subscribes with `EventSource` and refetches authoritative state on every event and every reconnect.
* **Currency:** all prices are Indian rupees (INR), stored as `NUMERIC(12,2)`.
* **Single process:** the worker and the event broadcaster live in memory, so run **one** application process. See [docs/known-limitations-and-future-improvements.md](docs/known-limitations-and-future-improvements.md).

| Endpoint | Who |
|---|---|
| `GET /api/products/{id}/auction`, `GET /api/products/{id}/bids`, `GET /api/products/{id}/auction/events` | public |
| `POST /api/products/{id}/bids` | BUYER (not the seller of that product) |

## Cart, checkout and orders

Signed-in **BUYER** accounts can buy fixed-price products and settled auctions they won.

* Add products to a persistent cart (`/cart`), review and place the order (`/checkout`), then pay on the order page (`/orders/:id`). Or use **Buy now** on a product page.
* Placing an order **reserves stock**; a failed payment or a cancellation releases it again. Orders that are never paid or cancelled keep their stock reserved (there is no expiry yet).
* **Payment is simulated.** There is no gateway and no card data. The order page offers *Payment succeeds* / *Payment fails* so both outcomes can be exercised; the API takes the same `simulate` field (`SUCCESS` or `FAILURE`).
* A buyer cannot buy their own listing. Prices, totals and statuses are always computed by the server.
* Details: [docs/api-reference.md](docs/api-reference.md), [docs/application-workflows.md](docs/application-workflows.md), [docs/database-design.md](docs/database-design.md).

## AI foundation (knowledge retrieval)

A provider-neutral AI layer and a shared RAG (retrieval-augmented generation) store on the existing PostgreSQL + pgvector database. On top of it, two LangGraph agents are available (next section).

- **Provider:** Gemini through the official `langchain-google-genai` integration; chat and embeddings are separate abstractions (`backend/app/ai/providers/`). Set `GEMINI_API_KEY` in `.env`; `LLM_MODEL` / `EMBEDDING_MODEL` may stay empty to use the defaults (`gemini-3.5-flash-lite`, `gemini-embedding-001`). Without a key the application runs normally and AI endpoints answer `503`.
- **Knowledge:** `.txt` / `.md` documents are loaded with LangChain, split with `RecursiveCharacterTextSplitter`, embedded (768 dimensions) and stored with their metadata (audience `BUYER`/`SELLER`, category, type, publication status). Retrieval returns only `PUBLISHED` documents of the requested audience.
- **API (ADMIN only):** `GET /api/ai/status`, `POST|GET /api/ai/knowledge/documents`, `GET|PATCH|DELETE /api/ai/knowledge/documents/{id}`, `POST /api/ai/knowledge/search`, `POST /api/ai/knowledge/ask`. See [docs/api-reference.md](docs/api-reference.md).
- **Sample data:** six demo documents in `backend/app/ai/knowledge_samples/`. Load them with an admin account present and a key configured (see [Accounts and roles](#accounts-and-roles-for-reviewers)):

```powershell
cd backend
uv run python -m app.ai.seed_knowledge
```

- **Tests** use fake providers and never call Gemini. A separate manual script, `uv run python scripts/ai_live_smoke.py` (from `backend/`), checks the real provider end to end against the `*_test` database.
- **Changing `EMBEDDING_MODEL`** requires re-ingesting knowledge documents; documents embedded with another model are not searched.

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
uv run ruff format --check .
uv run ruff check .

# Frontend
cd frontend
npm run lint
npm run build
```

## AI agents (LangGraph)

Two agents run on the foundation above, with conversation state stored in PostgreSQL checkpoints:

- **Search Agent** (buyers, `/assistant`, `POST /api/agents/search/chat`): finds and compares products from the live catalogue, explains hardware using buyer guides, remembers the conversation. Read-only: it cannot buy, bid or pay.
- **Listing Agent** (sellers, `/seller/assistant`, `POST /api/agents/listing/chat`): builds a validated draft from natural language, asks for what is missing, writes a description from the facts the seller gave, answers listing-rule questions from seller guidelines. It never saves or publishes: the seller creates the listing in the normal form.

Conversations belong to their creator and to one agent. Run the agent tests with `uv run pytest tests/test_agents.py`; a live check against Gemini (test database only) is `uv run python scripts/agents_live_smoke.py`. Details: [docs/architecture.md](docs/architecture.md) section 11b and [docs/api-reference.md](docs/api-reference.md).

## Current implementation status

**Implemented:**
- Foundation: `GET /`, `GET /api/health`, async SQLAlchemy session, Docker Compose PostgreSQL + pgvector, landing page with API status.
- Accounts: registration, login, logout, `/me`, JWT in an HttpOnly cookie, Argon2 hashing, role-based access control, signed session-bound CSRF protection, migration `0001`.
- Auctions: bidding with a transactional minimum-increment rule, anti-sniping, reserve-price settlement by a background worker, bid history, Server-Sent Events, auction panel on the product page (migration `0003`), prices in INR.
- Catalogue: categories, products and product images (migration `0002`), fixed-price and auction listings with business rules, draft/active/archived lifecycle, seller ownership, image upload and management, public search/filter/sort/pagination, seller dashboard and product form, minimal login/register pages, demo seed/reset.
- Orders: persistent cart, Buy Now, checkout, auction-winner checkout, order history, simulated payment, stock reservation and release (migration `0004`), cart/orders pages and purchase controls.
- AI foundation: provider abstraction (Gemini), pgvector knowledge store, ingestion, retrieval, grounded-answer validation, conversation-state tables (migration `0005`).
- AI agents: LangGraph Search Agent (buyers) and Listing Agent (sellers), PostgreSQL checkpointer (migration `0006`), `/api/agents/*`, chat pages.
- Tests: 495 PostgreSQL integration and unit tests (see [docs/testing-strategy.md](docs/testing-strategy.md)).

**Planned, not implemented:** a real payment gateway, product embeddings for semantic search, multi-process event delivery, admin UI for categories and role management, rate limiting, email verification and password reset.

## Documentation

| Document | Content |
|---|---|
| [docs/project-overview.md](docs/project-overview.md) | Purpose, capability status, roles, documentation map |
| [docs/requirements-and-functionalities.md](docs/requirements-and-functionalities.md) | Implemented functionality |
| [docs/architecture.md](docs/architecture.md) | Architecture, technology stack, key design decisions |
| [docs/backend-architecture.md](docs/backend-architecture.md) | Backend layers and request lifecycle |
| [docs/frontend-architecture.md](docs/frontend-architecture.md) | Frontend structure, routes, data flow |
| [docs/database-design.md](docs/database-design.md) | ER diagram, tables, constraints, migrations |
| [docs/api-reference.md](docs/api-reference.md) | Endpoints, payload examples, errors |
| [docs/authentication-and-security.md](docs/authentication-and-security.md) | JWT, RBAC, CSRF, upload security |
| [docs/application-workflows.md](docs/application-workflows.md) | Main workflows with diagrams |
| [docs/deployment-and-configuration.md](docs/deployment-and-configuration.md) | Configuration and deployment |
| [docs/testing-strategy.md](docs/testing-strategy.md) | Test approach and coverage |
| [docs/known-limitations-and-future-improvements.md](docs/known-limitations-and-future-improvements.md) | Limitations and planned work |
