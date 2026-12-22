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
* Buy-now is displayed but not purchasable (checkout is not implemented). A settled auction does not create an order.
* Bids cannot be retracted; a seller cannot cancel an auction that has bids except by archiving it (settlement still runs).
* Offset pagination for bid history (see above).
* Clock: all decisions use the application server's clock; the database server clock is not compared.
* Not load-tested; the concurrency tests race a handful of bidders.

## How planned features build on the catalogue data

| Planned feature | Needs from the catalogue |
|---|---|
| Cart and orders | `stock` decrement to 0 (allowed by the DB check), `price`/`buy_now_price`, an `orders` table referencing products and users; `ON DELETE RESTRICT` already protects history. A settled auction with a winner (`auctions.winner_user_id`, `winning_bid_amount`) is the natural input for creating an order |
| AI features | pgvector extension (already installed), an embedding column on `products`, description/specification text; `Category` for query filters |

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
