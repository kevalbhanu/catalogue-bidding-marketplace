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
