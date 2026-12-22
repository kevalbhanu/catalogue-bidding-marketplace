# Project overview

Items marked **Implemented** exist in the code and are covered by automated tests; items marked **Planned** do not exist yet.

## Purpose

The Catalogue Bidding Marketplace lets sellers list products either at a fixed price or as a timed auction, and lets visitors browse, search, filter and sort the catalogue. It is built as a **modular monolith**: one FastAPI backend process, one PostgreSQL database and one React single-page application.

## Capability status

| Area | Scope | Status |
|---|---|---|
| Foundation | Repository layout, `GET /`, `GET /api/health`, async database access, Docker Compose PostgreSQL (pgvector image), React landing page with API status badge | **Implemented** |
| Accounts and security | Registration, login, logout, JWT in an HttpOnly cookie, Argon2 password hashing, role-based access control, signed CSRF protection, migration `0001` | **Implemented** |
| Catalogue | Categories; fixed-price and auction listings; draft/active/archived lifecycle; image upload and management; public search, filtering, sorting and pagination; seller dashboard and product form; demo data; migration `0002` | **Implemented** |
| Auctions | Bid placement with a minimum increment, bid history, anti-sniping extension, reserve-price settlement by a background worker, Server-Sent Events, auction panel on the product page, INR pricing; migration `0003` | **Implemented** |
| Orders | Persistent cart, Buy Now, cart checkout, auction-winner checkout, order history and details, simulated (mock) payment, stock reservation and release, idempotent checkout; migration `0004` | **Implemented** |
| AI | Gemini provider layer, pgvector knowledge store (RAG), LangGraph Search Agent (buyers) and Listing Agent (sellers) with PostgreSQL checkpoints; migrations `0005`, `0006` | **Implemented** (product embeddings planned) |

The placeholder package `app/modules/bidding` is empty. The dependency `google-genai` is declared in `backend/pyproject.toml` but are not used by any code; `sse-starlette` serves the auction event stream. The `vector` PostgreSQL extension is installed by migration `0001`.

## Runtime components

```mermaid
flowchart LR
  Browser["React SPA<br/>(Vite dev server :5173)"] -- "Axios, cookies, JSON / multipart" --> API["FastAPI app<br/>(uvicorn :8000)"]
  API -- "SQLAlchemy async + asyncpg" --> DB[("PostgreSQL 16 + pgvector<br/>(Docker :5432)")]
  API -- "writes files" --> Disk[("backend/uploads/products/")]
  Browser -- "GET /uploads/products/*" --> API
  Browser -- "EventSource (SSE)" --> API
  API -- "background auction worker (in-process)" --> DB
```

* The **frontend** is a client: it validates input for fast feedback but the backend enforces every rule.
* The **backend** owns validation, authorisation and pricing rules and talks to PostgreSQL.
* **PostgreSQL** is the source of truth and enforces a second layer of rules with `CHECK`, `UNIQUE` and foreign-key constraints.
* **Uploaded images** are stored on the backend's local disk and served as static files from `/uploads/products`.

## Roles

| Role | Capabilities |
|---|---|
| Anonymous | Browse the catalogue, view active product details, register, log in |
| `BUYER` (assigned automatically at registration) | Everything anonymous can do, plus placing bids on auctions they do not own |
| `SELLER` | Create products; manage only their own products and images |
| `ADMIN` | Manage categories; manage any product and its images. Admins cannot create products, because a product needs a seller as owner |

Registration always creates a `BUYER`. Other roles are granted by trusted backend code; for development use `uv run python -m app.db.demo grant-role EMAIL SELLER` (see [deployment-and-configuration.md](deployment-and-configuration.md)).

## Documentation map

| Document | Content |
|---|---|
| [../README.md](../README.md) | Setup, run, test |
| [requirements-and-functionalities.md](requirements-and-functionalities.md) | Implemented functionality list |
| [architecture.md](architecture.md) | System architecture, technology stack, key design decisions |
| [backend-architecture.md](backend-architecture.md), [frontend-architecture.md](frontend-architecture.md) | Layer-level detail |
| [database-design.md](database-design.md) | Tables, constraints, indexes, migrations |
| [api-reference.md](api-reference.md) | Endpoints, payloads, errors |
| [authentication-and-security.md](authentication-and-security.md) | Authentication, RBAC, CSRF, upload security |
| [application-workflows.md](application-workflows.md) | Main workflows with diagrams |
| [deployment-and-configuration.md](deployment-and-configuration.md) | Configuration and deployment |
| [testing-strategy.md](testing-strategy.md) | Automated test approach and coverage |
| [known-limitations-and-future-improvements.md](known-limitations-and-future-improvements.md) | Limitations and planned work |
