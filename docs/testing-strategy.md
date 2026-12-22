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

## Automated coverage (495 tests)

Counts come from `pytest --collect-only`; parametrised cases are counted individually.

| File | Tests | Focus |
|---|---|---|
| `test_api.py` | 4 | `/` and `/api/health` (connected, and 503 on database failure) |
| `test_security.py` | 21 | Argon2 hashing and salts; JWT round trip and unique `jti`; rejection of empty, malformed, expired, wrongly signed, HS512, bad `sub`, string/boolean `ver` tokens; each missing required claim; `alg=none`; settings validation (`SameSite=none` needs secure cookies, unsupported `SameSite`, short secret not echoed) |
| `test_auth.py` | 47 | Register/login/me/logout; cookie attributes and configuration; generic 401; inactive and outdated-token users; concurrent duplicate registration; privileged roles cannot be requested; CSRF endpoint and logout CSRF; planted cookie/header pair and cross-session tokens rejected; CSRF token unit tests (round trip, `jti` binding, expiry, tampering); CORS for the frontend origin |
| `test_roles.py` | 8 | `require_roles` 401 vs 403, any-of semantics, idempotent assign/remove, cascade on user deletion |
| `test_migrations.py` | 11 | Upgrade on an empty database; downgrade keeps the `vector` extension and is repeatable; role seeding idempotent; unique email; duplicate role assignment; multiple roles; pgvector available; catalogue downgrade removes only catalogue tables; the database rejects 7 kinds of inconsistent product rows and accepts a valid one; the `0003` migration backfills auctions for existing auction products (scheduled, live and ended, never settled), downgrades without touching products, users, roles or the `vector` extension, and upgrades again; the `0004` migration downgrades dropping only the cart/order/payment tables (with rows present) and upgrades again |
| `test_categories.py` | 11 | Public vs admin lists, slug generation/normalisation, duplicate name/slug, update uniqueness, non-admins rejected, CSRF required, deletion rules |
| `test_products.py` | 49 | Draft creation for both listing types; 30 parametrised invalid payloads (19 fixed-price, 11 auction); unknown/inactive categories; buyer/anonymous rejected; CSRF; `seller_id` from the session; update, publish and listing-type switching; publish validation; status transitions; archive via `DELETE`; ownership (404), buyer rejection, admin override; seller dashboard filter; public visibility (drafts, archived, inactive categories); public detail does not leak private data |
| `test_search.py` | 29 | Title/description search (case-insensitive), literal `%`/`_`, SQL-injection string; category, listing-type and price filters; combined filters; sort modes; ending-soon; pagination metadata and boundaries; no overlap between pages; stable ordering on ties; empty results; 14 invalid query strings; list items expose card fields only |
| `test_images.py` | 23 | PNG/JPEG/WebP storage and serving; server-generated filename ignores a hostile client filename; only the product upload folder is served (a traversal request is 404); unsupported declared type; non-image content (text, HTML, empty, truncated headers); oversize; count limit; primary handling; reorder; delete removes row and file; ownership/admin; CSRF and authentication; file removed when the commit fails; primary image shown in catalogue cards; `detect_image_type` unit test |
| `test_demo_seed.py` | 3 | Seeding (33 products and 6 demo auctions) is deterministic and idempotent; reset removes only demo products; the demo seller account is disabled |

| `test_auctions.py` | 9 | Public auction info (INR, reserve hidden, no private data); status follows the clock; 404/409 for missing, draft and fixed-price products on all three public endpoints; the auction row is created with the product and follows edits (price sync, removal when the listing becomes fixed-price); pricing is frozen once bids exist; bid history is public, paginated, newest first and masked; database CHECK constraints, the one-auction-per-product rule, the bid-immutability trigger (UPDATE and direct DELETE rejected; deleting the product cascades), and an ADMIN cannot change a frozen auction |
| `test_bidding.py` | 26 | Accepted bid updates price/count and returns public data only; minimum-increment boundary (below, equal, above); 10 malformed bodies (zero, negative, text, three decimals, huge, `NaN`, null, missing, forbidden extra fields, overflow); 401/403 role/403 CSRF; seller cannot bid; scheduled, ended and settled auctions reject; archived, missing and fixed-price products; legacy auction rows get an auction row on first use; failed bids leave nothing behind; anti-sniping boundaries: just outside the window, exactly on it, inside it, repeated extensions, bid after the extended end, rejected bids never extend, client cannot control the extension |
| `test_auction_concurrency.py` | 7 | Real concurrent requests on separate database connections: two users with the same amount (exactly one wins), two users with different amounts, eight racing bidders, a lower bid waiting on the row lock while a higher one commits, a bid racing settlement (settlement first, bid rejected), a bid racing settlement (bid first: extends and settlement is deferred), and rollback on a failed commit. Invariants checked after each race: `bid_count` equals the number of bids, `current_price` equals the highest bid, every accepted bid beat the previous by the increment |
| `test_settlement.py` | 17 | No bids; highest bid wins; reserve rule (not met, met exactly, exceeded, no bids); public outcome and winner after settlement; idempotency; six concurrent settlements settle once; an unfinished auction is not settled; an extended auction settles only after its new end; `ENDED` then `SETTLED` (restart path); worker iteration starts, ends and settles; a failing auction is logged and retried while others proceed; bounded batches; worker start/stop without duplicate tasks |
| `test_auction_events.py` | 14 | Broadcaster routing, multiple subscribers, cleanup, bounded queue drops a slow subscriber; a bid event is delivered after commit with no private data; a rejected bid and a failed commit publish nothing; extension and settlement events; an edited schedule still yields `auction_started`; an event committed right after the response headers (the moment `onopen` fires) is delivered; bid responses and events carry the currency; the real ASGI stream delivers events, sends heartbeats, ignores other auctions, removes the subscription on disconnect and holds no database connection |

| `test_cart.py` | 17 | Empty cart; live pricing; same-product merge and stock limit; update, remove, clear; invalid bodies and quantities; client-supplied price, user id and total rejected; archived, draft, sold-out, missing and inactive-category products; auctions and own listings refused; carts isolated per user; 401, 403 role and 403 CSRF; availability flags and live price after a product change |
| `test_checkout.py` | 28 | Cart checkout (order fields, stock deducted, cart cleared, snapshot); empty cart; price taken at checkout; each unavailable case revalidated; multi-line atomic rollback; failure injected mid-transaction leaves nothing behind; mixed-currency guard; idempotent replay, per-buyer keys and rejection of a key reused for a different request; access control; Buy Now requires a key (422) and a new key is a new order; CORS allows the header; DB rejects contradictory status/payment states; Buy Now (database prices, extra fields rejected, ineligible products, replay, access control); auction-winner checkout (winning amount, non-winner 403, unsettled, reserve not met, no bids, retry after cancel, one live order, status endpoint, access control) |
| `test_payments.py` | 18 | Success and failure; stock restored once; repeated requests create no second payment; a success is never downgraded and a paid order cannot be cancelled; amount/currency mismatch; clients cannot set payment or order state; other buyers get 404; cancel releases stock once; a restocked product; order list pagination and isolation; response fields (no internal data); snapshots survive product edits and deletion; a sold-out active listing stays editable without making it purchasable; a stale stock edit is refused with 409 and an unrelated edit never touches stock |
| `test_order_concurrency.py` | 13 | Real concurrent clients on separate connections: last unit, 8 buyers for 3 units, 6 cart checkouts for 3 units, double-submitted checkout, concurrent same-key retries (checkout and Buy Now), opposite-order carts (no deadlock), a checkout blocked on a held product lock that then sees the reduced stock, racing success/failure payments (one winner, one payment row, consistent stock), cancel racing payment, six concurrent auction purchases (one order), one key used concurrently on two different products (one order, never a 500), six concurrent duplicate Buy Now requests with one key (one order), a seller stock edit racing a checkout (the sale is never overwritten) |

## AI foundation tests (94 tests)

No test calls Gemini: providers are replaced by `tests/ai_fakes.py` (a deterministic hashing embedder with 768 dimensions and a scripted chat model), and the test environment blanks `GEMINI_API_KEY`. Vector search, constraints and cascades run against real PostgreSQL + pgvector.

* `test_ai_units.py` (no database): provider defaults and protocol conformance, missing key, unknown provider, settings validation, retry behaviour (transient retried and bounded, permanent not retried, timeouts, status classification, vendor text not leaked), input validation, injection heuristics, prompt neutralising and context budget, grounded-answer validation, loader and chunking rules.
* `test_ai_knowledge.py`: authorization matrix (401 / 403 for buyer and seller / CSRF), status without secrets, ingestion persistence (chunks, metadata, vectors), idempotent and changed re-ingestion, duplicate text, invalid and oversized input, provider failure leaving the previous version intact, dimension mismatch, retrieval ranking on the sample dataset, buyer/seller separation, category and type filters, exclusion of `DRAFT` and `ARCHIVED` documents, `top_k` limits, lifecycle (list, get, patch, delete with cascade), grounded answers (valid, fabricated citation, no context skips the model, provider failure, unconfigured provider), and conversation persistence with ownership.
* `test_ai_migration.py`: `0005` downgrade keeps pgvector and earlier tables; upgrade again.

* Embedding-model compatibility: after a model change retrieval and answering return `409` without an embedding or chat call; re-ingesting one document makes only it retrievable; an empty store is an empty result, not a conflict.
* Unknown or retired model names classify as a configuration error.

**Live provider check (manual, outside the suite):** `uv run python scripts/ai_live_smoke.py` uses the configured key against the isolated `*_test` database and cleans up after itself. It prints model names, dimensions and results, never the key.

**Not covered by automation:** live Gemini calls, retrieval quality with real embeddings, and the faithfulness of generated prose.

## Agent tests (`tests/test_agents.py`, 45 tests; `tests/test_ai_migration.py` adds the 0006 downgrade)

The real API, graphs, checkpointer and PostgreSQL are used; only the chat model and the embedder are scripted fakes (the live Gemini check is the separate script `scripts/agents_live_smoke.py`, not part of pytest).

* **Search:** real catalogue results and live stock/price; invented ids dropped; drafts, archived products and filters respected; no-results answer without a model reply; unverified figures replaced; auction state; buyer-only knowledge with citations; knowledge outage degrades to a warning; follow-up comparison using earlier results and real specifications; comparison ids must come from earlier results; purchase requests refused with no order, cart or stock change; prompt injection in product text cannot close the data block.
* **Listing:** draft built and validated, not saved; missing information requested; fabricated specifications, prices, stock, title figures and description numbers are dropped; auction rule errors and unknown categories reported; follow-up refinement from the persisted draft; seller-only guidelines; rules questions answered with citations; publish requests refused; improving an owned product never changes it; another seller's product is `404`.
* **Platform:** cross-user isolation (read, chat, delete, list), a thread only runs its own agent, roles and CSRF, input validation, busy and full conversations (`409`), model failure leaves no checkpoint or message and a retry sees the message once, deletion removes checkpoints, graphs are acyclic, agent modules reference no write services, saver round trip / isolation / rollback / foreign key; failed first messages leave no conversation (buyer and seller), a failed follow-up keeps its history, checkpoint cleanup runs while the conversation lock is held; a price needs a price cue and a stock quantity a quantity cue (a `16 GB` or `2 units` number never becomes the price).

## Not covered by automated tests
* **Frontend:** there are no unit or end-to-end tests. The frontend is type-checked (`tsc -b` in the build) and linted (oxlint). Adding Vitest and Testing Library is listed under improvements.
* **Load:** the concurrency tests race at most eight bidders or buyers; there is no load or soak testing, and no test with several application processes (the worker and broadcaster are single-process by design).
* **Browser event streams:** the SSE tests drive the ASGI application directly; `EventSource` reconnection after a network drop was not tested.
* **Image decoding:** content is verified by signature and structure only; pixel data is not decoded.

## Manual browser verification
A single manual session exercised the application in a browser with the development servers running. It is **not** part of the automated suite and has not been repeated for every change. It covered: the catalogue grid and URL-driven filters; the anonymous redirect from `/seller/products` to `/login`; sign-in; client-side validation messages on an empty product form; creating, uploading a PNG for, and publishing a fixed-price product; the public detail page showing the uploaded image; the edit page's image manager; and rejection of a fake image with a visible error message.

Not exercised in a browser during that session: the product form's auction fields, image reorder/primary/delete controls, the archive confirmation dialog and small-screen layouts.

A second manual session exercised the auction features against the development database with both servers running (desktop width unless noted):
* INR formatting on the catalogue and detail pages; the auction panel with status, current price, countdown and bid history;
* signing in as a newly registered buyer; client-side rejection of a too-low bid and of a three-decimal amount; a valid bid placed through the form (price, count and history updated);
* a second bidder's bid placed through the API while the page was open: the page updated by itself (no reload), with "Live updates on" displayed;
* anti-sniping: a bid inside the final two minutes raised the remaining time above two minutes;
* settlement seen live: when the extended end passed, the panel changed to *Settled* with "reserve price was not met" without a reload;
* anonymous visitor sees "Sign in to place a bid", and after signing in is returned to the product; the seller of a listing sees "This is your own listing";
* a 375 px wide viewport for the top of the panel.

Not exercised in a browser: the server's too-low message in the form (the client check intercepted those inputs), a *Sold to …* result, a scheduled auction page, `EventSource` reconnection after the server was stopped, the lower half of the panel (history table) at mobile width, and the INR labels on the product form.

## Adding a test
```python
async def test_example(client, session_maker):
    category = await make_category(session_maker, "Books")
    headers = await sign_in(client, session_maker, "s@example.com", (RoleName.SELLER,))
    response = await client.post("/api/products", json=product_payload(category.id), headers=headers)
    assert response.status_code == 201
```
`sign_in` (in `tests/helpers.py`) creates the user, logs in through the real endpoint and returns the CSRF header; call it again to switch users inside one test.
