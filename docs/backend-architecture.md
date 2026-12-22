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

## Cross-cutting pieces

* **Settings** (`core/config.py`): `pydantic-settings` reads the repo-root `.env`. `jwt_secret_key` is a required `SecretStr`. Image storage is configured by `upload_dir`, `max_upload_bytes` (5 MiB), `max_images_per_product` (8). Cached by `lru_cache`; tests set environment variables **before** the first import.
* **DB session** (`db/session.py`): one async engine, `async_sessionmaker(expire_on_commit=False)`; `get_db` yields one session per request.
* **Base and mixins** (`db/base.py`): constraint naming convention (predictable migration names), `TimestampMixin`, `utcnow()`.
* **Security** (`core/security.py`): password hashing, JWT create/decode, CSRF token create/verify.
* **Errors** (`core/errors.py`): `DomainError` (+ `NotFoundError` 404, `ConflictError` 409, `DomainValidationError` 422, `PayloadTooLargeError` 413, `UnsupportedMediaError` 415).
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
* **Logout** increments `token_version` with an atomic `UPDATE … SET token_version = token_version + 1`.

## Static files

`main.py` mounts `StaticFiles` at `/uploads/products` pointing at `<UPLOAD_DIR>/products`. Because only that folder is mounted, nothing else in the upload directory is reachable, and Starlette rejects `..` path traversal.
