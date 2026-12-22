# Known limitations and future improvements

## Limitations of the current implementation

### Catalogue and search
* `ILIKE '%term%'` cannot use B-tree indexes: fine for thousands of products, slow for millions. Upgrade path: `pg_trgm` GIN index, then PostgreSQL full-text search, then pgvector semantic search (planned).
* No relevance ranking: search results are ordered by the chosen sort only.
* Offset pagination (`OFFSET n`) gets slower on very deep pages and can show a product twice/skip one if rows are inserted between page loads. Keyset pagination is the upgrade.
* "Price" for auctions is the **starting** price; there is no current-bid price (bidding is planned, not implemented).
* Ended auctions (`auction_end_at` in the past) stay `ACTIVE` and visible in the general catalogue until auction closing is implemented (planned). They are excluded only from the `ending_soon` sort.
* Single currency (USD); no tax/shipping model.

### Products
* Editing an `ACTIVE` auction's price/dates is allowed. Once bidding exists such edits must be locked (planned).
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
* Times of "x left" are computed once per render, not live-ticking.

### Security (see also [authentication-and-security.md](authentication-and-security.md))
No rate limiting or login lockout; no password reset/email verification; logout revokes all devices; CSRF token reusable for the JWT's lifetime; `COOKIE_SECURE=false` locally.

## How planned features build on the catalogue data

| Planned feature | Needs from the catalogue |
|---|---|
| Bidding | `products.listing_type = AUCTION`, `starting_price`, `reserve_price`, `buy_now_price`, `auction_start_at/end_at`; a `bids` table referencing `products.id`; a rule freezing edits once a bid exists; a job/closing logic that moves ended auctions out of `ACTIVE`; real-time updates (SSE, `sse-starlette` is already declared) |
| Cart and orders | `stock` decrement to 0 (allowed by the DB check), `price`/`buy_now_price`, an `orders` table referencing products and users; `ON DELETE RESTRICT` already protects history |
| AI features | pgvector extension (already installed), an embedding column on `products`, description/specification text; `Category` for query filters |

## Suggested improvements (ordered by value)
1. Frontend tests (Vitest + Testing Library) for `validate`, `toInput`, `ProductFilters`, `RequireRole`.
2. Pillow-based image validation/resizing and thumbnails.
3. Category admin screen and an admin-guarded endpoint to grant roles.
4. `pg_trgm` index for search.
5. Rate limiting on login/register.
6. Move uploads to object storage behind the same `image_url` contract.
7. Dedicated lightweight "session status" endpoint returning 200 for anonymous users.
