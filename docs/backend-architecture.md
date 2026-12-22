# Backend architecture

Python 3.12, FastAPI, async SQLAlchemy 2, asyncpg, Alembic, Pydantic v2. Source: `backend/app`.

## Layers and the rule that holds them together

```mermaid
flowchart TD
  R["Router<br/>app/modules/*/router.py<br/>HTTP only: parse, call service, shape response"]
  D["Dependencies<br/>app/core/dependencies.py<br/>auth, roles, CSRF, DB session"]
  S["Service<br/>app/services/*.py<br/>business rules + transactions (commit/rollback)"]
  Rp["Repository<br/>app/repositories/*.py<br/>SQL queries, never commits"]
  M["Models<br/>app/models/*.py<br/>SQLAlchemy tables"]
  Sc["Schemas<br/>app/schemas/*.py<br/>Pydantic request/response shapes"]
  DB[("PostgreSQL")]
  R --> D
  R --> S
  R -. validates with .-> Sc
  S --> Rp --> M --> DB
  S -. raises .-> E["DomainError<br/>app/core/errors.py"]
  E -. "exception handler (main.py)" .-> R
```

**Rules**
1. **Routers are thin.** They declare the URL, the dependencies (who may call it) and the schema; then call exactly one service function.
2. **Services own transactions.** Only services call `session.commit()` / `rollback()`. A request therefore either fully succeeds or leaves nothing behind.
3. **Repositories never commit.** They `flush()` when they need database-generated results (e.g. surface a unique violation immediately).
4. **Services raise `DomainError` subclasses**, not `HTTPException`. One handler in `main.py` converts them to JSON, so services stay framework-free and testable.
5. **Schemas validate shape; services validate meaning.** Pydantic checks types, lengths and ranges; the service checks cross-field and stateful rules (category active? listing consistent? legal status change?); the database `CHECK`s are the last line.

## Request lifecycle (generic)

1. uvicorn receives the request; Starlette's CORS middleware answers pre-flights and adds CORS headers.
2. FastAPI matches the route and resolves dependencies **in the order they appear in the function signature**: e.g. `seller: SellerUser` (decode JWT cookie → load user → check role) then `_csrf: CsrfProtected` (compare cookie, header and signature) then `db: DbSession`.
3. The request body / query string is validated into a Pydantic model (422 on failure).
4. The router calls the service with the session and the validated data.
5. The service uses repositories, applies rules, commits, re-reads the object with all relations loaded.
6. The router converts the ORM object to a response schema (`model_validate`, `from_attributes=True`) and FastAPI serialises it.
7. A raised `DomainError` is converted to `{"detail": ...}` by `domain_error_handler`.

## Modules

| Module | Router | Service | Repository | Schemas | Models |
|---|---|---|---|---|---|
| Health | `api/routes/health.py` | – | – | – | – |
| Auth | `modules/auth/router.py` | `services/auth_service.py` | `repositories/user_repository.py` | `schemas/auth.py` | `models/{user,role,user_role}.py` |
| Categories | `modules/categories/router.py` | `services/category_service.py` | `repositories/category_repository.py` | `schemas/category.py` | `models/category.py` |
| Products | `modules/products/router.py` | `services/product_service.py` | `repositories/product_repository.py` | `schemas/product.py` | `models/product.py` |
| Product images | `modules/products/images.py` | `services/image_service.py` | (uses product repository) | `schemas/product.py` | `models/product.py` (`ProductImage`) |
| Auctions and bids | `modules/auctions/router.py` | `services/auction_service.py`, `services/auction_events.py` | `repositories/auction_repository.py` | `schemas/auction.py` | `models/auction.py` (`Auction`, `Bid`) |
| Cart | `modules/cart/router.py` | `services/cart_service.py` | `repositories/order_repository.py` | `schemas/order.py` | `models/order.py` (`Cart`, `CartItem`) |
| Checkout and orders | `modules/orders/router.py` | `services/order_service.py`, `services/payment_service.py`, `services/payment_provider.py` | `repositories/order_repository.py` | `schemas/order.py` | `models/order.py` (`Order`, `OrderItem`, `MockPayment`) |
| Auction worker | – (started in `main.py` lifespan) | `workers/auction_worker.py` calling `auction_service.advance` | – | – | – |

## Cross-cutting pieces

* **Settings** (`core/config.py`): `pydantic-settings` reads the repo-root `.env`. `jwt_secret_key` is a required `SecretStr`. Image storage is configured by `upload_dir`, `max_upload_bytes` (5 MiB), `max_images_per_product` (8). Auctions are configured by `auction_min_bid_increment` (Decimal, > 0), `auction_anti_snipe_window_seconds` (≥ 0), `auction_anti_snipe_extension_seconds` (> 0) and `auction_worker_interval_seconds` (> 0); invalid values stop the application at start-up. Cached by `lru_cache`; tests set environment variables **before** the first import.
* **DB session** (`db/session.py`): one async engine, `async_sessionmaker(expire_on_commit=False)`; `get_db` yields one session per request.
* **Base and mixins** (`db/base.py`): constraint naming convention (predictable migration names), `TimestampMixin`, `utcnow()`.
* **Security** (`core/security.py`): password hashing, JWT create/decode, CSRF token create/verify.
* **Errors** (`core/errors.py`): `DomainError` carries an optional `extra` mapping that the handler merges beside `detail` (used for `current_price` and `minimum_bid` on a too-low bid) (+ `NotFoundError` 404, `ConflictError` 409, `DomainValidationError` 422, `PayloadTooLargeError` 413, `UnsupportedMediaError` 415).
* **Slugs** (`core/slug.py`): `slugify()` — NFKD-fold to ASCII, lowercase, hyphen-separate.

## Loading related data in async code

Async SQLAlchemy cannot lazy-load: touching an unloaded relationship raises `MissingGreenlet`. The product relationships are therefore declared `lazy="raise"` and the repository loads exactly what responses need:

```python
_LOAD = (joinedload(Product.category), joinedload(Product.seller), selectinload(Product.images))
```
* `joinedload` — one `JOIN` for to-one relations.
* `selectinload` — one extra `SELECT … WHERE product_id IN (…)` for the images collection (no N+1).
* After a write, services **re-read** the product (`populate_existing=True`) instead of trusting in-memory state, so the response reflects what is in the database.

**Gotcha found during development:** an earlier version overrode `User.roles` loading on the joined seller. When the seller *is* the current user, both are the same identity-map object, so the override reset the logged-in user's roles and the next role check crashed. The repository now uses the default loading for the seller.

## Concurrency decisions

* **Unique violations** (category name/slug, product slug) are pre-checked for friendly errors and also caught as `IntegrityError` → 409, because two simultaneous requests can pass the pre-check.
* **Image operations** load the product with `SELECT … FOR UPDATE`. Two uploads to the same product are serialised, so the image limit and "one primary" cannot be violated by a race.
* **Bids, extensions and settlement** lock `SELECT … FOR UPDATE` the product row, then the auction row, always in that order (see the next section).
* **Logout** increments `token_version` with an atomic `UPDATE … SET token_version = token_version + 1`.

## Auction engine

### Bid transaction (`auction_service.place_bid`)

```mermaid
sequenceDiagram
  participant R as Router (BUYER + CSRF)
  participant S as auction_service
  participant DB as PostgreSQL
  participant H as Broadcaster
  R->>S: place_bid(bidder from session, product_id, amount)
  S->>DB: BEGIN; SELECT product FOR UPDATE
  S->>DB: SELECT auction FOR UPDATE
  S->>S: now = clock (after the lock); state from now vs start/end
  alt not live, own listing, or amount < current + increment
    S-->>R: ConflictError (rolled back, nothing published)
  else accepted
    S->>DB: INSERT bid; UPDATE auction price and count
    S->>DB: UPDATE product end time if inside the anti-snipe window
    S->>DB: COMMIT
    S->>H: publish bid_placed (+ auction_extended)
    S-->>R: BidAccepted
  end
```

* The bidder is the authenticated user; the request body accepts only `amount` (unknown fields → 422).
* `amount` is a `Decimal` with at most two places; it is compared with `current_price + auction_min_bid_increment` using Decimal arithmetic.
* The stored `status` can lag behind the clock (SCHEDULED → LIVE happens by time). The service derives the real state from `now` and the product's start/end times (`lifecycle_status`); only `SETTLED` is purely stored.
* The first bid must also be at least current price + increment, where the initial current price equals the starting price.

### Lifecycle and settlement

`start_if_due`, `end_if_due` and `settle` each lock product then auction, re-check their precondition against the **latest committed** end time, change state, commit and then publish. `advance` runs the three in order, each in its own transaction. `settle` picks the highest bid (amounts strictly increase, so there are no ties); it wins when there is no reserve or the amount is at least the reserve. Otherwise the auction is settled with no winner (`winner_user_id` and `winning_bid_amount` stay null). A second call finds `SETTLED` and returns `False`; an extended auction is not due, so it returns `False` until the new end time.

### Worker (`workers/auction_worker.py`)

`AuctionWorker` is started and stopped in the application lifespan. Each iteration (default every 5 s) reads at most 50 candidate product ids (unsettled auctions whose end time, or start time for scheduled ones, has passed) and calls `auction_service.advance` for each in its own session. The candidate list is only a hint; every step re-checks under the row locks. One failing auction is logged with its product id and retried on the next iteration; the loop itself survives errors. All state is in PostgreSQL, so a restart simply continues.

### Events (`services/auction_events.py`)

An in-memory `Broadcaster` keeps a set of subscriptions per product. Each subscription has a bounded `asyncio.Queue` (50 events). `publish` never blocks: when a queue is full the subscriber is removed and its stream ends, and the browser's reconnect-and-refetch recovers. The SSE endpoint (`modules/auctions/router.py`) validates the product, releases its database connection, and streams events with `sse-starlette` (heartbeat comment every 15 s); the `finally` of the stream generator removes the subscription when the client disconnects.

## Static files

`main.py` mounts `StaticFiles` at `/uploads/products` pointing at `<UPLOAD_DIR>/products`. Because only that folder is mounted, nothing else in the upload directory is reachable, and Starlette rejects `..` path traversal.

## Cart, checkout and orders

### One rule set

`cart_service.purchase_problem(product, quantity, buyer)` returns why a product cannot be bought (or nothing). The cart, Buy Now and checkout all call it, so the rules cannot drift apart: product is `ACTIVE` and fixed-price, its category is active, `stock >= quantity`, and the buyer is not the seller.

### Checkout transaction (`order_service`)

1. Lock the buyer's cart row (created on demand with `INSERT … ON CONFLICT DO NOTHING`, then `SELECT … FOR UPDATE`). This serialises a buyer's own double submits.
2. If an `Idempotency-Key` was sent (always the case for Buy Now), look for an existing order with that key; return it if found. The lookup happens after the lock so racing retries line up.
3. Lock all product rows in ascending id order (`FOR UPDATE`), reading fresh values.
4. Validate every line; any failure raises and the transaction rolls back untouched.
5. Deduct stock, insert the order with its snapshot lines, delete the cart lines, commit.

Buy Now follows the same steps without a cart. Auction checkout locks the product and then the auction (the same order bidding and settlement use) and checks, in this order: settled (409), has a winner (409), caller is the winner (403), no live order for the auction (409), stock available (409).

### Payment and cancellation

`pay_order`, `cancel_order` and the payment-failure path lock the **order row first, then its products in ascending id order**. They act only on `PENDING_PAYMENT` orders, so a payment, a failed payment and a cancel racing each other end with exactly one winner and the stock is restored at most once. The simulated provider (`MockPaymentProvider.charge`) returns a result and an internal reference; swapping in a real provider would replace only that class.

### Lock order

Every code path takes locks in one global order: **cart → order → product (by id) → auction**. Bidding and settlement keep their existing product → auction order. A consistent order is what prevents deadlocks; two carts holding the same products in opposite order are covered by a test.

### Errors

`ForbiddenError` (403) was added to `core/errors.py` next to the existing domain errors; all new rules raise `DomainError` subclasses and the global handler renders them.

### Idempotency details

`Idempotency-Key` is unique per buyer in the database. Buy Now compares the stored order (product and quantity) with the new request and answers 409 on a mismatch; cart checkout answers 409 if the key matches an order but the cart is not empty. Two requests racing with one key but different products share no product lock, so the unique index stops the second and the service reports the same 409 instead of a server error.

### Stock edits by sellers

`update_product` locks the product row (the same lock checkout takes) and then, when the request changes `stock`, compares the current value with the required `expected_stock`; a difference raises 409 before anything is written. Requests that omit `stock` never write it (partial update via `exclude_unset`). Because the check runs under the row lock, a seller edit and a checkout racing each other either apply in sequence (the edit first, then the sale from the new stock) or the edit is refused. The lock order stays product, then auction (`sync_with_product`).

## AI foundation

| Piece | Location | Role |
|---|---|---|
| Provider interfaces | `app/ai/providers/base.py` | `ChatProvider`, `EmbeddingProvider` protocols |
| Gemini implementation | `app/ai/providers/gemini.py` | Only module importing `langchain-google-genai`; lazy client, API key checked on first use |
| Registry and caching | `app/ai/providers/factory.py` | Name -> implementation; one cached client per process; `get_chat_provider` / `get_embedding_provider` dependencies |
| Resilience | `app/ai/providers/resilience.py` | `asyncio.wait_for` timeout, bounded retries with exponential backoff and jitter for transient errors only, vendor-error translation; vendor messages are never logged or returned |
| Errors | `app/ai/errors.py` | `AIConfigurationError` (503), `AITransientError` (503), `AIPermanentError` (502), `AIResponseError` (502); all `DomainError`s |
| Loading, chunking | `app/ai/rag/` | UTF-8 `.txt`/`.md` via langchain-core `Blob`; `RecursiveCharacterTextSplitter` using `RAG_CHUNK_SIZE` / `RAG_CHUNK_OVERLAP` |
| Safety and validation | `app/ai/safety.py`, `app/ai/validation.py`, `app/ai/prompts.py` | Input limits, prompt-structure neutralising, heuristic injection flags, citation validation, prompt templates |
| Services | `app/services/knowledge_service.py`, `rag_service.py`, `conversation_service.py` | Ingestion lifecycle, retrieval, grounded answers, threads |
| Router | `app/modules/ai/router.py` | ADMIN-only endpoints under `/api/ai` |

**Ingestion is an upsert keyed by `source`:** `created`, `unchanged` (same text, model and metadata: nothing is embedded), `metadata_updated` (same text: no re-embedding) or `updated` (new text or embedding model: chunks replaced in one transaction, `version` incremented). The same text under a different source for the same audience is a `409`. A provider failure leaves the previous version intact because writes happen only after embedding succeeds.

**Embedding-model compatibility:** every document records the `embedding_model` it was embedded with, and retrieval only considers documents whose model equals the currently configured `EMBEDDING_MODEL`. If published documents exist for the audience but none match, retrieval fails fast with `409` (before any embedding call) telling the administrator to re-ingest; if only some match, the stale ones are skipped and a warning is logged. Changing `EMBEDDING_MODEL` therefore requires re-ingesting existing documents (the same source and text is re-embedded automatically because the stored model differs).

**Retrieval:** `SET LOCAL hnsw.iterative_scan = relaxed_order` is issued before the query so the HNSW index keeps scanning until the `PUBLISHED`/audience/category filters are satisfied. `RAG_MIN_SCORE` drops weak matches; `top_k` is capped by `RAG_MAX_TOP_K`.

**Logging** (`app.ai` logger): operation, latency, attempt numbers, chunk and result counts. Never keys, queries, answers or document text.

**Phase 7 hook points:** `ConversationState` for graph state, `conversation_service.load_state` / `save_messages`, `knowledge_service.retrieve` as the retrieval tool (audience-scoped), the provider dependencies. Agent endpoints must authorise on the server like any other route; a model never decides access.

## Agents

`app/ai/agents/{search,listing}.py` build the graphs, `app/ai/graph/{state,checkpointer,common}.py` hold shared state and the PostgreSQL checkpoint saver, `app/ai/tools/{catalogue,knowledge}.py` are the read-only tools, `app/ai/grounding.py` checks figures, `app/ai/agent_prompts.py` holds the prompts, `app/services/agent_service.py` enforces ownership, locking, rollback and message recording, and `app/modules/agents/router.py` exposes the endpoints. See [architecture.md](architecture.md) section 11b for the flow.
