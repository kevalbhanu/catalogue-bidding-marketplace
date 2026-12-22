# Known limitations and future improvements

## Limitations of the current implementation

### Catalogue and search
* `ILIKE '%term%'` cannot use B-tree indexes: fine for thousands of products, slow for millions. Upgrade path: `pg_trgm` GIN index, then PostgreSQL full-text search, then pgvector semantic search (planned).
* No relevance ranking: search results are ordered by the chosen sort only.
* Offset pagination (`OFFSET n`) gets slower on very deep pages and can show a product twice/skip one if rows are inserted between page loads. Keyset pagination is the upgrade.
* Catalogue cards and price filters use the **starting** price for auctions; the live price is shown on the product page (`auctions.current_price`).
* Settled or ended auctions stay `ACTIVE` and visible in the catalogue (they show as ended on the detail page). They are excluded only from the `ending_soon` sort.
* Single currency (INR, enforced by a `CHECK`); no currency conversion, tax or shipping model. The 33 original demo products keep their small numeric prices; they are simply INR demo prices (nothing was converted or rescaled), so a water bottle can show ₹24. The demo auctions use rupee-scale prices.

### Products
* An `ACTIVE` auction's price and schedule can be edited until it receives its first bid; afterwards they are frozen (409).
* `stock` has no behaviour yet (no purchases); the database allows `0` for future "sold out".
* Slugs are unique identifiers but the public URLs use the product UUID; slug-based URLs are not implemented.
* A user cannot be deleted while they own products (`ON DELETE RESTRICT`); there is no user-deletion feature anyway.
* No audit trail of product edits.

### Images
* Content is verified by signature and structure but **pixels are not decoded or re-encoded**: a file with valid headers and corrupt data would be stored. Adding Pillow to decode, strip metadata and resize is the robust fix (not added to avoid a new dependency).
* No thumbnails/resizing: full-size images are shown in cards (`loading="lazy"` helps).
* Local disk storage is single-node; scale-out requires shared/object storage.
* Orphan files can remain if the process crashes between "file written" and "row committed". A periodic cleanup job (list files not referenced by `product_images`) is the remedy.
* Starlette spools the whole multipart body before the size check runs; enforce a limit at the proxy.

### Administration and roles
* No admin UI for categories (API only), no UI/endpoint to grant `SELLER`/`ADMIN` (dev CLI only), and no seller onboarding.
* Admin cannot create products on behalf of a seller.

### Frontend
* No automated frontend tests.
* Auth pages are minimal: no password reset, no email verification, no "remember me".
* The auth probe `GET /api/auth/me` returns 401 for anonymous visitors, which browsers log as a red console error. It is handled (treated as "signed out") but noisy; returning `200 null` from a dedicated endpoint would silence it.
* Archive uses `window.confirm`.
* The CSRF header is read from `document.cookie`, which works because frontend and API share the host (`localhost`). A deployment on unrelated domains would need the token from `GET /api/auth/csrf` kept in memory instead.
* Catalogue-card "x left" labels are computed once per render; only the auction panel has a live countdown. The countdown uses the browser's clock (display only; the server decides).

### Security (see also [authentication-and-security.md](authentication-and-security.md))
No rate limiting or login lockout; no password reset/email verification; logout revokes all devices; CSRF token reusable for the JWT's lifetime; `COOKIE_SECURE=false` locally.

### Auctions
* **Single process only.** The settlement worker and the SSE broadcaster are in-memory. With several Uvicorn workers or replicas, events published in one process do not reach clients connected to another, and every process runs a worker. Fix: a shared event channel (Redis pub/sub or PostgreSQL `LISTEN/NOTIFY`) plus one scheduled worker or leader election.
* **No event replay.** `Last-Event-ID` is not honoured; a client that was disconnected misses events. The UI compensates by refetching authoritative state on every (re)connection, but a third-party client must do the same.
* **A slow SSE client is dropped** when 50 events queue up; its browser reconnects and refetches.
* **Settlement latency:** up to one worker interval (default 5 s) after the end time; until then the page shows "Bidding has closed. Settling the result…".
* The minimum bid also applies to the first bid (current price starts at the starting price), so the starting price itself is never an accepted bid.
* Bidder names are masked first name + last initial; two bidders can look alike. The winner is not notified; there is no email.
* The auction `buy_now_price` is displayed only; it is not a purchase shortcut. A settled auction creates an order only when the winner chooses *Complete purchase*.
* Bids cannot be retracted; a seller cannot cancel an auction that has bids except by archiving it (settlement still runs).
* Offset pagination for bid history (see above).
* Clock: all decisions use the application server's clock; the database server clock is not compared.
* Not load-tested; the concurrency tests race a handful of bidders.

### AI foundation
* **No live-provider verification in CI.** All tests use fakes. `backend/scripts/ai_live_smoke.py` is a separate manual script (real key and network, isolated `*_test` database) covering embedding, chat, ingestion, retrieval, grounded answers and failure handling.
* **Model availability is outside the code.** Google retires model names (for example `gemini-2.5-flash` returned 404 "no longer available to new users" for a current key). The built-in defaults may therefore go stale; set `LLM_MODEL` / `EMBEDDING_MODEL` explicitly. A retired or misspelt name is reported as a `503` configuration error.
* **Retrieval is vector-only.** No keyword or hybrid search, no re-ranking, no query rewriting; quality depends on the embedding model and on chunking (`RAG_CHUNK_SIZE`, `RAG_CHUNK_OVERLAP`).
* **Fixed vector width.** `vector(768)` is part of the schema; another width needs a migration and re-ingestion. Changing `EMBEDDING_MODEL` makes existing documents unsearchable (retrieval returns `409`, or skips them if some are current) until each is re-ingested; ingestion re-embeds automatically because the stored model differs.
* **Text formats only.** `.txt` and `.md`; no PDF, HTML or image extraction.
* **Injection defence is partial.** The pattern scan is a heuristic and the prompt instruction is advisory; the actual safeguard is that model output cannot act. Citation validation cannot prove that prose is faithful to its sources.
* **Knowledge management is API-only** (no admin UI), and retries are per call without a circuit breaker or rate limiter.
* **Conversation history is windowed, not summarised.** The agents persist full graph state in PostgreSQL checkpoints (see the Agents section below) but send the model only the last `AGENT_HISTORY_MESSAGES` messages.
* **Cost control.** Token use is bounded per call, but there is no per-user quota or spend tracking.

## How planned features build on the catalogue data

| Planned feature | Needs from the catalogue |
|---|---|
| Cart and orders | Implemented; see the orders section below |
| AI features | Knowledge store and provider layer implemented (see the AI foundation section); the Search and Listing agents (LangGraph) are implemented; product embeddings remain |

## Suggested improvements (ordered by value)
1. Frontend tests (Vitest + Testing Library) for `validate`, `toInput`, `ProductFilters`, `RequireRole`.
2. Pillow-based image validation/resizing and thumbnails.
3. Category admin screen and an admin-guarded endpoint to grant roles.
4. `pg_trgm` index for search.
5. Rate limiting on login/register.
6. Move uploads to object storage behind the same `image_url` contract.
7. Dedicated lightweight "session status" endpoint returning 200 for anonymous users.
8. Shared event broker and a single scheduled worker so the auction engine can run on several processes.
9. Frontend tests for `AuctionPanel` (countdown, bid validation, event-driven refetch) and a Playwright test of a two-browser bidding session.

### Cart, checkout and orders

* **Payment is a simulation.** No gateway, refunds, partial payments, receipts or webhooks. The `simulate` field is a test hook that must not exist in production.
* **No expiry for unpaid orders.** An order awaiting payment holds its stock until paid or cancelled. Fix: a scheduled job that cancels stale orders using the same cancel service.
* **Prices are live in the cart.** The cart does not warn that a price changed since the item was added; the buyer sees the current price and the order uses it. Fix: store the price at add time and show a change notice.
* **Reservation is per order, not per cart.** Items in a cart are not held; a checkout can fail because someone else bought the last unit first.
* **Auction winners** have no payment deadline and are not notified; an unpaid winner order can be cancelled and recreated indefinitely. Second-chance offers are not implemented.
* **Single currency (INR).** Mixed-currency carts are impossible by constraint and rejected by a guard in the service.
* **Not in scope:** shipping, addresses, taxes, discounts and coupons, seller-side order management, order history for sellers, email notifications, and admin order tools.
* **Concurrency evidence:** race tests use up to eight concurrent clients against one PostgreSQL server in one process; there is no load test and no multi-process test.
* **Idempotency:** keys are stored forever with the order. Buy Now requires one; cart checkout treats it as optional and is otherwise protected by the emptied cart. A key replays the original order even if that order has since been cancelled; a new attempt needs a new key.

* **Stock edits are compare-and-set.** A change to `stock` must carry `expected_stock`; a mismatch is a 409, so a stale form cannot overwrite units sold or reserved since it loaded. The check compares values, so a stock that returned to the same number (sale then cancellation) is accepted, which is harmless. Product edits other than stock use last-write-wins on their own fields.
* **Placing an order does not carry an expected total.** The checkout page shows the current total, but the order is created at the price read under the lock; if the price changed in between, the buyer sees the new total on the order page before paying and can cancel. Fix: an optional `expected_total` on checkout that rejects a mismatch.
* **A sold-out listing stays ACTIVE** and visible with *Out of stock*. The seller can edit its other fields without restocking; setting stock needs a value of at least 1; re-publishing a zero-stock listing is refused.

## Agents (LangGraph)

* **Keyword catalogue search.** The Search Agent uses the existing substring search, one keyword at a time. Synonyms, typos and meaning-based matching need product embeddings (not built).
* **Wording is model-written.** Facts come from tools and the reply is checked for invented amounts, but the check is coarse (it cannot catch a wrong claim that reuses a real number). Product cards are always exact.
* **Price and stock need a cue.** A price is accepted only next to ₹, Rs, INR, rupees or a price word, and stock only next to a quantity word; phrasing such as "two units" (number words) or a bare "45000" is not accepted and the assistant asks again.
* **Listing drafts are not saved.** A seller copies the draft into the listing form; the form is not pre-filled. Images are not handled. Dates must include a time zone.
* **Checkpoints grow.** Every step of every turn is stored until the conversation is deleted; there is no pruning. Conversations are capped at `AGENT_MAX_THREAD_MESSAGES` and history sent to the model is windowed, with no summarisation.
* **No streaming, no rate limiting, no per-user cost limits.** Each message makes up to three model calls.
* **Single-writer per conversation.** A second request on a busy conversation fails with `409` instead of queueing.
* **No approval workflow.** Agents have no write tools, so none is needed; any future write action would need an explicit confirmation design.
