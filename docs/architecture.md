# Architecture

## 1. Modular monolith

One FastAPI process, one PostgreSQL database, one separate React SPA. Backend layers have one job each:

| Layer | Location | Responsibility |
|---|---|---|
| Router | `app/modules/<module>/router.py`, `app/api/routes/` | HTTP only: parse request, map domain errors to status codes, set cookies |
| Service | `app/services/` | Business rules and **transaction boundaries** (commit/rollback) |
| Repository | `app/repositories/` | SQL via async SQLAlchemy; never commits |
| Models | `app/models/` | Typed SQLAlchemy 2 mappings |
| Core | `app/core/` | Settings, security primitives (hashing, JWT), FastAPI dependencies |

Dependencies point one way: router → service → repository → models. `app/core/dependencies.py` is the only place that turns a cookie into a `User`.

## 2. Database model

Summary (full ER diagram, constraints and indexes: [database-design.md](database-design.md)):

```
users 1 ──< user_roles >── 1 roles
categories 1 ──< products >── 1 users (seller)
products 1 ──< product_images
products 1 ──── 1 auctions 1 ──< bids >── 1 users (bidder)
users 1 ── 1 carts 1 ──< cart_items >── 1 products
users 1 ──< orders 1 ──< order_items >── 0..1 products ;  orders 1 ── 0..1 mock_payments
```

- `users`: `id` (UUID, generated in Python), `email` (unique, lowercase), `full_name`, `hashed_password`, `is_active`, `token_version`, `created_at`, `updated_at` (timestamptz, UTC).
- `roles`: `id`, `name` (unique: `BUYER`, `SELLER`, `ADMIN`), `description`.
- `user_roles`: composite PK `(user_id, role_id)` (so duplicates are impossible); both FKs `ON DELETE CASCADE`.

A user may hold several roles at once. There is deliberately no `role` column on `users`. The migration also runs `CREATE EXTENSION IF NOT EXISTS vector` (pgvector) in preparation for embeddings; nothing uses it yet.

## 3. Authentication flow

1. `POST /api/auth/register`: validate (extra fields such as `roles` are rejected with 422), normalize email, hash with Argon2id, insert the user, assign `BUYER` in trusted service code, commit. A duplicate email, including a lost race on the unique index, becomes `409`.
2. `POST /api/auth/login`: look up the user, verify the password (against a dummy hash when the email is unknown, to even out timing), require `is_active`, issue a JWT. Every failure returns the same `401 Invalid email or password`.
3. The server sets two cookies: `access_token` (HttpOnly JWT) and `csrf_token` (readable by JS). The JWT is never in the JSON body.
4. `POST /api/auth/logout` increments `users.token_version` atomically, which invalidates all tokens issued earlier, and clears both cookies.

Argon2 hashing/verification runs in a worker thread (`asyncio.to_thread`) so it does not block the event loop.

## 4. JWT validation flow

Claims: `sub` (user UUID), `exp`, `iat`, `jti`, `ver` (token version). HS256, secret from `JWT_SECRET_KEY` (min 32 chars, no default), lifetime from `JWT_ACCESS_TOKEN_EXPIRE_MINUTES` (default 30).

`get_current_user` → read `access_token` cookie → `decode_access_token` (algorithm pinned to HS256, all five claims required, `alg: none`/other algorithms rejected, `sub` must be a UUID, `ver` an int) → load user → require `is_active` and `user.token_version == ver`. Any failure is a generic `401 Not authenticated`.

## 5. Role authorization flow

`require_roles("SELLER", "ADMIN")` returns a dependency that authenticates first (401 if that fails), then allows the request if the user holds **at least one** listed role, else `403`. Roles are loaded together with the user (`lazy="selectin"`), so authorization adds no per-request query.

Roles other than `BUYER` can only be granted by trusted backend code (`user_repository.assign_role`). No public endpoint does it yet; admin tooling for role management is planned, not implemented.

## 6. Cookie and CSRF strategy

- `access_token`: `HttpOnly`, `Path=/`, `Max-Age` = token lifetime, `Secure` / `SameSite` / `Domain` from settings. `SameSite=none` is refused unless `COOKIE_SECURE=true`.
- CSRF uses a **signed, session-bound double-submit cookie**: the token is `<exp>.<nonce>.<HMAC-SHA256(secret, jti|exp|nonce)>`, so a cookie planted from a sibling subdomain cannot be forged and a token from another session never matches the JWT `jti`; it expires with the JWT. The server issues a `csrf_token` cookie (not HttpOnly, otherwise JS could not echo it). State-changing authenticated requests must send the same value in the `X-CSRF-Token` header. The server compares the two with `secrets.compare_digest`. The token is independent of the JWT.
- `GET /api/auth/csrf` (requires the access cookie) issues a fresh token for the current session. Use it when the SPA cannot read the cookie, such as a frontend and API on different sites.
- Enforced on `POST /api/auth/logout` and every product, category and image write route via the `CsrfProtected` dependency, declared after the role dependency. Every future authenticated `POST/PUT/PATCH/DELETE` must do the same.
- CORS: only origins in `CORS_ORIGINS`, `allow_credentials=True` (never `*`), and `X-CSRF-Token` is an allowed header.

**React client:** the Axios instance uses `withCredentials: true` and a request interceptor (`src/services/api.ts`) that copies the `csrf_token` cookie into `X-CSRF-Token` on non-GET requests (works because frontend and API share the host `localhost`; `fetchCsrfToken()` remains available for cross-site deployments). Never put the JWT in `localStorage`. Browser `EventSource` sends cookies with `withCredentials: true`, so the future SSE endpoint can use the same `get_current_user` dependency.

## 7. Security limitations and future improvements

- No rate limiting or lockout on login/register (brute force and enumeration by registration `409` are possible).
- No email verification or password reset.
- Logout invalidates **all** sessions of the user (single `token_version`), not just the current device.
- CSRF token is not rotated per request and is reusable within a session until it expires; an XSS on the origin defeats any CSRF defence.
- No refresh tokens; users re-login every 30 minutes.
- Passwords have length limits (8–128) but no breached-password check.
- JWT secret rotation is not supported (single key).
- No audit log of authentication events.

## 8. Product catalogue

Detailed documents: [database-design.md](database-design.md), [backend-architecture.md](backend-architecture.md), [frontend-architecture.md](frontend-architecture.md), [api-reference.md](api-reference.md).

* **Data:** `categories` 1—N `products` N—1 `users` (seller); `products` 1—N `product_images`. Money is `NUMERIC(12,2)`; status and listing type are VARCHAR + CHECK; JSONB specifications; database CHECK constraints repeat the pricing rules; a partial unique index allows one primary image per product.
* **Layering:** router → service → repository → model. Services own transactions and raise `DomainError`s that one handler in `main.py` converts to `{"detail": ...}`. Relationships use `lazy="raise"` and are loaded explicitly by the repository.
* **Access:** public reads (active products in active categories only); a SELLER writes only their own products (other sellers receive 404); ADMIN manages categories and may manage any product. `seller_id` always comes from the session.
* **Images:** local disk (`UPLOAD_DIR/products/<uuid>.<ext>`), content verified from bytes, served by `StaticFiles` at `/uploads/products`; the database stores only the relative URL.
* **Search:** `ILIKE` with escaped wildcards, filters on category/type/price (`COALESCE(price, starting_price)`), five sort modes, SQL pagination with an `id` tie-breaker.
* **Frontend:** TanStack Query for server state, filters in the URL, `AuthProvider` + `RequireRole` for the seller area, one Axios client with a CSRF interceptor.

## 9. Auction engine

Detailed documents: [backend-architecture.md](backend-architecture.md) (bid flow), [database-design.md](database-design.md), [application-workflows.md](application-workflows.md).

* **State:** `auctions` (one row per auction product: status, current price, bid count, winner) and `bids` (immutable accepted bids). The product keeps `auction_start_at`/`auction_end_at`, so there is one authoritative end time that anti-sniping extends.
* **Consistency:** every bid, extension and settlement locks the product row and then its auction row (`SELECT … FOR UPDATE`) in one transaction. The same lock order is used everywhere, so competing operations serialise and cannot deadlock. Nothing relies on in-process locks.
* **Time:** the clock is read after the lock is acquired, so a bid that waited is judged against the committed (possibly extended) end time.
* **Settlement:** a background `asyncio` task polls for due auctions, but each candidate is re-checked under row locks. Settlement is idempotent.
* **Realtime:** Server-Sent Events from an in-memory broadcaster. Events are published only after the transaction commits and carry no private data. The browser treats events as a prompt to refetch authoritative state.
* **Single process:** the worker and the broadcaster are in-process. Several workers or replicas need a shared broker for events and a coordinated worker; see [known-limitations-and-future-improvements.md](known-limitations-and-future-improvements.md).

## 10. Orders and payments

Detailed documents: [backend-architecture.md](backend-architecture.md), [database-design.md](database-design.md), [application-workflows.md](application-workflows.md).

* **Stock is reserved when the order is created** (`PENDING_PAYMENT`) and released exactly once if the order is cancelled or its payment fails. `products.stock` stays the only inventory counter.
* **Consistency:** checkout, payment and cancellation run in one transaction under row locks taken in one order (cart, order, products by id, auction). Overselling is prevented by the product lock, not by application checks alone, and is covered by real concurrent tests.
* **Retries:** an `Idempotency-Key` (required for Buy Now, optional for cart checkout) makes a repeated request return the original order.
* **Payment is simulated** behind a small provider class; a real gateway would replace that class and drop the `simulate` field.
* **Snapshots:** order lines copy title and price, so history is unaffected by later catalogue changes.

## 11a. AI foundation

`app/ai` holds everything provider- or LangChain-specific; services and routers depend only on the interfaces in `app/ai/providers/base.py`.

```
router (ADMIN) -> knowledge_service / rag_service -> repositories -> PostgreSQL + pgvector
                         |-> EmbeddingProvider / ChatProvider (Gemini via LangChain, behind retries and timeouts)
```

* **Providers.** `ChatProvider` and `EmbeddingProvider` are separate protocols. A registry in `providers/factory.py` maps the configured name to an implementation and caches one client per process; FastAPI dependencies expose them so tests substitute fakes. Retries, timeouts and error translation live in `providers/resilience.py`, so the vendor SDK never appears outside `providers/gemini.py`.
* **Ingestion.** Load (langchain-core `Blob`, UTF-8) -> split (`RecursiveCharacterTextSplitter`) -> embed in batches -> store document, chunks and vectors in one transaction. Embedding happens before any row is locked.
* **Retrieval.** Query embedding -> cosine-distance search over `knowledge_chunks` joined to `knowledge_documents`, always filtered to `PUBLISHED` and one audience (optionally category and document type).
* **Why not `langchain-postgres`/PGVector.** It needs a second driver and its own schema, and cannot take part in the document lifecycle (versioning, publication, atomic replacement) that this schema models with ordinary SQLAlchemy tables.
* **Answering.** `rag_service` retrieves, builds a prompt that marks documents as untrusted data, asks for structured output (`GroundedAnswer`), and validates citations against what was retrieved. Output is text only: no AI result changes authorization or business state.
* **Conversation state.** `conversation_threads` / `conversation_messages` store short-term context; `user_ai_preferences` stores long-term preferences separately. `ConversationState` (`app/ai/conversation.py`) is a LangGraph state schema (`add_messages` reducer, `thread_id`). The agents persist their graph state with a PostgreSQL checkpointer (section 11b).

## 11b. Agents (LangGraph)

Two agents sit on the AI foundation: a read-only **Search Agent** for buyers and a **Listing Agent** that prepares seller drafts. Both are small LangGraph graphs (`app/ai/agents/`) built per request, with the database session, user and providers captured in closures.

```
router (BUYER / SELLER + CSRF) -> agent_service -> graph.ainvoke -> nodes -> tools (read-only) -> services / repositories
                                       |                |-> ChatProvider (plans, writes wording)
                                       |                '-> PostgresCheckpointSaver -> agent_checkpoints*
                                       '-> conversation_threads / conversation_messages
```

**Search Agent** (`start_turn -> plan -> catalogue | compare | education -> respond`)

* `plan` asks the model for a typed `SearchPlan` (intent, up to three keywords, category, listing type, price range, sort). Category slugs are checked against active categories; comparison ids must come from the products shown earlier in the same conversation.
* `catalogue` searches each keyword through the public catalogue query and merges the results (the catalogue search matches one text fragment, so a whole sentence would find nothing). Only ACTIVE products in active categories are visible. `compare` loads full public details. Auction price, status and bid count come from the `auctions` row. `education` retrieves BUYER knowledge only.
* `respond` asks for a structured `SearchReply`. Recommended ids are intersected with the tool results, citations with the retrieved chunks, and any amount in the wording that no tool returned replaces the answer with a deterministic summary. No results, refusals (buy, bid, pay) and clarifications are answered without a model call. Product cards in the response are read from the database, never from the model.

**Listing Agent** (`start_turn -> extract -> merge -> question | guidelines -> write? -> validate -> respond`)

* `extract` returns only what the seller stated (`ListingExtraction`). `merge` adds it to the draft kept in the checkpointed state, and keeps a value only if the seller stated it: a specification or title figure must appear in the seller's messages, a price must sit next to a price cue (₹, Rs, INR, rupees, "price", "starting", "reserve") and a stock quantity next to a quantity cue (units, pcs, stock, quantity, available). Anything else is dropped and reported as warnings.
* `guidelines` retrieves SELLER knowledge; `write` generates a description from the stated facts only (rejected if it contains a figure that is not already a fact); `validate` resolves the category among active categories, builds `ProductCreate` and runs `product_service.validate_listing`, returning `missing` and `errors`. Questions about listing rules reuse `rag_service.answer_question` with the SELLER audience.
* Nothing is inserted. A draft with `ready: true` is created by the seller through the normal listing form, where every existing rule applies again. A request to publish is refused.

**Shared design**

* **State.** `SearchState` / `ListingState` (`app/ai/graph/state.py`) are `TypedDict`s with the `add_messages` reducer. Per-turn scratch keys are reset by `start_turn`; `last_products` and `draft` are carried between turns.
* **Persistence.** `PostgresCheckpointSaver` (`app/ai/graph/checkpointer.py`) stores LangGraph checkpoints in `agent_checkpoints` / `agent_checkpoint_writes` through SQLAlchemy and asyncpg, keyed by the thread id with a foreign key to `conversation_threads` (`ON DELETE CASCADE`). The official `langgraph-checkpoint-postgres` package was not used: it needs a second driver (psycopg), its async mode does not run on the Windows event loop, and it creates its tables outside Alembic.
* **Ownership.** The checkpointer does no authorization. `agent_service` resolves the thread through the caller's user id (another user's thread is `404`), requires the thread audience to match the agent (BUYER for search, SELLER for listing), and only then runs the graph. Whoever cannot open a thread never causes a checkpoint to be read.
* **Concurrency.** A run locks the thread row `FOR NO KEY UPDATE` with a lock timeout (`409` when busy). The weaker lock is required because checkpoint writes from other connections take a `FOR KEY SHARE` lock on the same row.
* **Failure.** On any error `adelete_after` removes the checkpoints written during the run (while the conversation lock is still held, so it cannot delete a concurrent request's checkpoints) and the transaction is rolled back, so a retry does not see the failed message twice. A conversation created by the failed request itself is deleted too, so failed first messages leave no empty conversations. Errors surface as the existing `AI*Error` responses (`503` / `502`) with generic text.
* **Bounds.** Both graphs are acyclic: each tool runs at most once per message. A recursion limit, a message cap per conversation (`AGENT_MAX_THREAD_MESSAGES`), a history window and a per-answer product cap bound cost and size.
* **What agents cannot do.** The graphs hold only read tools (catalogue queries, knowledge retrieval). No cart, order, payment, bid or product write function is reachable; a test scans the agent modules to keep it that way. Bidding, settlement, stock, orders and payments remain deterministic backend operations.

## 11. Technology stack

Versions are the installed versions from `backend/uv.lock` and `frontend/package-lock.json`.

| Layer | Technology | Version | Role |
|---|---|---|---|
| Backend | Python | 3.12 | Runtime |
| | FastAPI / Starlette / Uvicorn | 0.168.4 / 1.11.2 / 0.58.0 | Web framework, ASGI toolkit, server |
| | SQLAlchemy (asyncio) + asyncpg + greenlet | 2.1.10 / 0.32.0 / 3.5.6 | ORM and PostgreSQL driver |
| | Alembic | 1.20.1 | Migrations |
| | Pydantic / pydantic-settings | 2.14.4 / 2.16.4 | Schemas and configuration |
| | PyJWT | 2.15.1 | JWT |
| | pwdlib (Argon2) | 0.4.2 | Password hashing |
| | python-multipart | 0.0.37 | Multipart upload parsing |
| | email-validator | ≥ 2.4.0 | `EmailStr` |
| Frontend | React / React DOM | 19.3.1 | UI |
| | React Router | 7.18.8 | Routing |
| | TanStack Query | 5.108.9 | Server-state cache |
| | Axios | 1.22.0 | HTTP client |
| | lucide-react | 1.95.0 | Icons |
| | Vite / TypeScript | 8.4.5 / 7.1.2 | Build and type checking |
| Database | PostgreSQL + pgvector | 16 (`pgvector/pgvector:pg16`) | Persistence |
| Tooling | uv, npm, pytest 9.2.0, pytest-asyncio 1.5.0, httpx 0.29.0, ruff 0.17.8, oxlint 1.99.0 | | Dependency management, tests, lint |
| Realtime | sse-starlette 4.0.1 | | Server-Sent Events for live auctions |
| Declared, unused | google-genai 3.12.0 | | Reserved for planned features |
| Agents | langgraph 1.3.5 | | Search and Listing agent graphs, custom PostgreSQL checkpointer |

## 12. Key design decisions

| Decision | Reason |
|---|---|
| Modular monolith with router → service → repository layering | One deployable and one transaction scope; business rules testable without HTTP |
| Services own transactions; repositories never commit | A business operation is atomic and the unit of work is explicit |
| Domain errors mapped by one exception handler | Services stay framework-free; one error response shape |
| JWT in an HttpOnly cookie plus signed, session-bound CSRF token | Not readable by scripts; works with browser event streams; CSRF resists cookie planting |
| `token_version` revocation | Real logout with stateless tokens |
| Pricing and lifecycle rules in Pydantic, service layer and database CHECK constraints | Defence in depth: bypassing one layer cannot store an inconsistent product |
| `NUMERIC(12,2)` / `Decimal`, JSON strings | Exact money arithmetic |
| Archive instead of delete; `ON DELETE RESTRICT` foreign keys | Preserves history and prevents accidental cascades |
| Non-owner sellers receive 404 | Draft products are not discoverable |
| Reserve price hidden from the public detail (`has_reserve_price` only) | A reserve price is confidential to bidders |
| `ILIKE` search with SQL pagination and an `id` tie-breaker | Adequate for the catalogue size, no extra infrastructure, stable pages |
| Local-disk images behind a relative URL contract | No cloud dependency; storage can change without changing the API |
| Image content verified from bytes; random server-side filenames | Declared type and client filename are never trusted |
| Row lock (`FOR UPDATE`) for image operations | Serialises concurrent image changes on one product |
| TanStack Query for server state; filters in the URL | Cache invalidation after writes; shareable, bookmarkable views |
| Tests on an isolated PostgreSQL database | Constraint, index and SQL behaviour match production |
| Row locks (product, then auction) for bids, extensions and settlement | The database serialises competing writers; correct across connections and restarts |
| Anti-sniping inside the bid transaction | The extension and the accepted bid commit or fail together |
| Events published only after commit; clients refetch on every event | A rejected or rolled-back bid is never announced; the UI cannot drift from the database |
| SSE instead of WebSockets | One-way server push over plain HTTP, automatic browser reconnection, works with the existing cookie model |
| One currency (INR) enforced by a `CHECK` constraint | No ambiguous amounts; conversion is out of scope |
