# Testing strategy

## Principles
1. **Real PostgreSQL, never SQLite.** Unique indexes, `CHECK` constraints, partial unique indexes, cascades, `NUMERIC`, `ILIKE`, `FOR UPDATE` and pgvector behave differently or do not exist in SQLite.
2. **Test through the public API** (`httpx.AsyncClient` + `ASGITransport`) so routing, dependencies, validation, services and SQL run together; add focused unit tests for pure logic (`detect_image_type`, JWT and CSRF token functions, settings validation) and direct SQL tests for database constraints.
3. **The suite cannot touch the development database** (guards below).

## Isolation
* A separate database `marketplace_test`, created once: `docker exec marketplace-db psql -U marketplace -d postgres -c "CREATE DATABASE marketplace_test"`.
* `backend/tests/conftest.py` aborts (`pytest.exit`) unless `TEST_DATABASE_URL` names a database ending in `_test` that differs from the development `DATABASE_URL`.
* It then overwrites `DATABASE_URL`, `JWT_SECRET_KEY` and cookie/upload settings in `os.environ` **before the app is imported**, so the app's cached settings never point at the development database or the real secret. Uploads go to a temporary directory (limits: 1 MiB per file, 3 images per product), removed at exit.
* `alembic upgrade head` runs once per session in a subprocess. Each test starts and ends with `TRUNCATE users, categories CASCADE` (products and images follow through foreign keys; the seeded roles survive).
* Each test uses its own `NullPool` engine and the `get_db` dependency is overridden to use it.

## Running
```powershell
cd backend
uv run pytest -q
uv run ruff format --check .
uv run ruff check .
cd ..\frontend
npm run lint
npm run build
```

## Automated coverage (204 tests)

Counts come from `pytest --collect-only`; parametrised cases are counted individually.

| File | Tests | Focus |
|---|---|---|
| `test_api.py` | 4 | `/` and `/api/health` (connected, and 503 on database failure) |
| `test_security.py` | 21 | Argon2 hashing and salts; JWT round trip and unique `jti`; rejection of empty, malformed, expired, wrongly signed, HS512, bad `sub`, string/boolean `ver` tokens; each missing required claim; `alg=none`; settings validation (`SameSite=none` needs secure cookies, unsupported `SameSite`, short secret not echoed) |
| `test_auth.py` | 47 | Register/login/me/logout; cookie attributes and configuration; generic 401; inactive and outdated-token users; concurrent duplicate registration; privileged roles cannot be requested; CSRF endpoint and logout CSRF; planted cookie/header pair and cross-session tokens rejected; CSRF token unit tests (round trip, `jti` binding, expiry, tampering); CORS for the frontend origin |
| `test_roles.py` | 8 | `require_roles` 401 vs 403, any-of semantics, idempotent assign/remove, cascade on user deletion |
| `test_migrations.py` | 9 | Upgrade on an empty database; downgrade keeps the `vector` extension and is repeatable; role seeding idempotent; unique email; duplicate role assignment; multiple roles; pgvector available; catalogue downgrade removes only catalogue tables; the database rejects 7 kinds of inconsistent product rows and accepts a valid one |
| `test_categories.py` | 11 | Public vs admin lists, slug generation/normalisation, duplicate name/slug, update uniqueness, non-admins rejected, CSRF required, deletion rules |
| `test_products.py` | 49 | Draft creation for both listing types; 30 parametrised invalid payloads (19 fixed-price, 11 auction); unknown/inactive categories; buyer/anonymous rejected; CSRF; `seller_id` from the session; update, publish and listing-type switching; publish validation; status transitions; archive via `DELETE`; ownership (404), buyer rejection, admin override; seller dashboard filter; public visibility (drafts, archived, inactive categories); public detail does not leak private data |
| `test_search.py` | 29 | Title/description search (case-insensitive), literal `%`/`_`, SQL-injection string; category, listing-type and price filters; combined filters; sort modes; ending-soon; pagination metadata and boundaries; no overlap between pages; stable ordering on ties; empty results; 14 invalid query strings; list items expose card fields only |
| `test_images.py` | 23 | PNG/JPEG/WebP storage and serving; server-generated filename ignores a hostile client filename; only the product upload folder is served (a traversal request is 404); unsupported declared type; non-image content (text, HTML, empty, truncated headers); oversize; count limit; primary handling; reorder; delete removes row and file; ownership/admin; CSRF and authentication; file removed when the commit fails; primary image shown in catalogue cards; `detect_image_type` unit test |
| `test_demo_seed.py` | 3 | Seeding is deterministic and idempotent; reset removes only demo products; the demo seller account is disabled |

## Not covered by automated tests
* **Frontend:** there are no unit or end-to-end tests. The frontend is type-checked (`tsc -b` in the build) and linted (oxlint). Adding Vitest and Testing Library is listed under improvements.
* **Concurrency and load:** the row-lock behaviour is a design decision, not stress-tested.
* **Image decoding:** content is verified by signature and structure only; pixel data is not decoded.

## Manual browser verification
A single manual session exercised the application in a browser with the development servers running. It is **not** part of the automated suite and has not been repeated for every change. It covered: the catalogue grid and URL-driven filters; the anonymous redirect from `/seller/products` to `/login`; sign-in; client-side validation messages on an empty product form; creating, uploading a PNG for, and publishing a fixed-price product; the public detail page showing the uploaded image; the edit page's image manager; and rejection of a fake image with a visible error message.

Not exercised in a browser: the auction form, image reorder/primary/delete controls, the archive confirmation dialog, and small-screen layouts. Those paths are covered only by the API tests (backend behaviour) and by type checking.

## Adding a test
```python
async def test_example(client, session_maker):
    category = await make_category(session_maker, "Books")
    headers = await sign_in(client, session_maker, "s@example.com", (RoleName.SELLER,))
    response = await client.post("/api/products", json=product_payload(category.id), headers=headers)
    assert response.status_code == 201
```
`sign_in` (in `tests/helpers.py`) creates the user, logs in through the real endpoint and returns the CSRF header; call it again to switch users inside one test.
