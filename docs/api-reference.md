# API reference

Base URL (development): `http://localhost:8000`. Interactive docs: `/docs` (Swagger UI), `/openapi.json`.  Request and response examples are at the end of this document.

## Conventions

* **Format:** JSON, except image upload (`multipart/form-data`).
* **Authentication:** HttpOnly cookie `access_token` set by login. Send requests with credentials (`withCredentials: true` in Axios).
* **CSRF:** every state-changing authenticated request (`POST`, `PUT`, `PATCH`, `DELETE` other than login/register) must carry header `X-CSRF-Token` equal to the `csrf_token` cookie. The frontend adds it automatically (`services/api.ts`). Check order: authentication (401) → role (403) → CSRF (403 `CSRF validation failed`).
* **Errors:** domain errors are `{"detail": "<message>"}` with the status below (a too-low bid adds `current_price` and `minimum_bid` beside `detail`). Request-validation errors (FastAPI/Pydantic) are `{"detail": [{"loc": [...], "msg": "...", "type": "..."}]}` with status 422.
* **Money:** decimal **strings** (`"99.50"`), 2 decimal places. Every amount is in Indian rupees; product and auction payloads carry `"currency": "INR"`.
* **Timestamps:** ISO-8601 with offset (UTC). Request datetimes must include a timezone.
* **IDs:** UUIDs. A malformed UUID in the path → 422.

| Status | Meaning here |
|---|---|
| 401 | Not logged in / expired / revoked token |
| 403 | Wrong role, or missing/invalid CSRF token |
| 404 | Not found — **also** returned when a seller asks for another seller's product (so draft products cannot be discovered) |
| 409 | Duplicate name/slug, category still has products, image limit reached; bidding: auction not live, own listing, bid below the minimum; auction edit once bids exist |
| 413 | Image larger than the limit |
| 415 | Unsupported or non-image upload |
| 422 | Validation or business-rule failure |

## Endpoints

### System
| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/` | – | Service banner |
| GET | `/api/health` | – | `200 {"status":"healthy","database":"connected"}`; `503 {"status":"unhealthy","database":"unavailable","detail":"Database connection failed"}` |

### Authentication — see [authentication-and-security.md](authentication-and-security.md)
| Method | Path | Auth | Description |
|---|---|---|---|
| POST | `/api/auth/register` | – | 201; creates a `BUYER`; unknown fields → 422; duplicate email → 409 |
| POST | `/api/auth/login` | – | 200; sets `access_token` + `csrf_token` cookies; generic 401 on any failure |
| GET | `/api/auth/csrf` | session | Re-issues a CSRF token bound to the current session |
| POST | `/api/auth/logout` | session + CSRF | Revokes all tokens, clears cookies |
| GET | `/api/auth/me` | session | Current user with roles |

### Categories
| Method | Path | Role | Description |
|---|---|---|---|
| GET | `/api/categories` | public | Active categories, ordered by name: `id,name,slug,description` |
| GET | `/api/categories/{slug}` | public | One active category; inactive/unknown → 404 |
| GET | `/api/admin/categories` | ADMIN | All categories including inactive, with `is_active`, timestamps |
| POST | `/api/categories` | ADMIN + CSRF | 201; `slug` optional (generated from name) |
| PATCH | `/api/categories/{category_id}` | ADMIN + CSRF | Partial update; `name`/`slug`/`is_active` cannot be `null` |
| DELETE | `/api/categories/{category_id}` | ADMIN + CSRF | 204; 409 if any product references it |

### Products — public
| Method | Path | Description |
|---|---|---|
| GET | `/api/products` | Catalogue search. Query parameters below. Returns `Page[ProductListItem]` |
| GET | `/api/products/{product_id}` | Active product in an active category, otherwise 404 |

**`GET /api/products` query parameters** (unknown parameters → 422)

| Parameter | Type / limits | Default | Behaviour |
|---|---|---|---|
| `search` | string 1–100 | – | case-insensitive substring in title **or** description; `%` and `_` are matched literally |
| `category` | category **slug** | – | unknown slug → empty result |
| `listing_type` | `FIXED_PRICE` \| `AUCTION` | – | |
| `min_price`, `max_price` | decimal ≥ 0, ≤ 2 decimals | – | applied to `COALESCE(price, starting_price)`; `min > max` → 422 |
| `sort_by` | `newest` \| `oldest` \| `price_low_to_high` \| `price_high_to_low` \| `ending_soon` | `newest` | `ending_soon` returns only auctions whose end time is in the future |
| `sort_order` | `asc` \| `desc` | per mode | overrides the direction of the mode's sort key |
| `page` | int 1–100000 | 1 | |
| `page_size` | int 1–100 | 12 | |

Ordering always ends with the product `id` as a tie-breaker, so pages never overlap or skip when keys tie.

### Products — seller/admin management
| Method | Path | Role | Description |
|---|---|---|---|
| GET | `/api/seller/products` | SELLER | Own products (all statuses); `?status=`, `page`, `page_size`; newest first |
| POST | `/api/products` | SELLER + CSRF | 201; always `DRAFT`; `seller_id` from session; body rejects `seller_id`, `status`, `slug` |
| GET | `/api/products/{id}/manage` | SELLER (owner) / ADMIN | Full detail incl. `status`, `seller_id`, `reserve_price` |
| PATCH | `/api/products/{id}` | SELLER (owner) / ADMIN + CSRF | Partial update incl. `status`; absent fields unchanged, explicit `null` clears optional fields. **Changing `stock` requires `expected_stock`** (the stock the caller saw): if the current stock differs (orders change it), the request is refused with 409 and nothing changes; sending only one of the two gives 422. Omitting `stock` never touches it. A sold-out `ACTIVE` listing can be edited without restocking; publishing needs stock |
| DELETE | `/api/products/{id}` | SELLER (owner) / ADMIN + CSRF | **Archives** (status `ARCHIVED`), returns the product; idempotent |

### Product images (SELLER owner / ADMIN, CSRF)
| Method | Path | Description |
|---|---|---|
| POST | `/api/products/{id}/images` | 201; multipart field `file`; returns the full product. First image becomes primary |
| PUT | `/api/products/{id}/images/order` | Body `{"image_ids":[...]}` — must list every image exactly once |
| PUT | `/api/products/{id}/images/{image_id}/primary` | Make this image primary |
| DELETE | `/api/products/{id}/images/{image_id}` | 204; removes row and file; promotes the next image if the primary was removed |

### Auctions and bids

An *auction product* is a product with `listing_type = AUCTION`. The product must be `ACTIVE` in an active category; otherwise these endpoints answer 404 (a fixed-price product answers 409 "This product is not an auction").

| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/api/products/{id}/auction` | public | `AuctionInfo` (below) |
| GET | `/api/products/{id}/bids` | public | `Page[Bid]`, newest first; `page` (default 1), `page_size` (1–100, default 10) |
| POST | `/api/products/{id}/bids` | BUYER + CSRF | Place a bid. Body `{"amount": "250.00"}` only; 201 `BidAccepted` |
| GET | `/api/products/{id}/auction/events` | public | Server-Sent Events stream (below) |

**`AuctionInfo`:** `product_id`, `auction_id`, `status` (`SCHEDULED` \| `LIVE` \| `ENDED` \| `SETTLED`, derived from the clock for unsettled auctions), `currency`, `starting_price`, `current_price`, `minimum_next_bid` (current price + increment), `has_reserve_price` (the amount is never returned), `buy_now_price` (display only), `auction_start_at`, `auction_end_at` (the latest, possibly extended), `bid_count`, `outcome` (`NOT_SETTLED` \| `SOLD` \| `NO_BIDS` \| `RESERVE_NOT_MET`), `winner` (`{name, amount}` after settlement only; `null` otherwise) and `settled_at`.

**`Bid`:** `id`, `amount`, `bidder_name` (masked: "Aarav S."), `created_at`. No email or user id is exposed.

**`BidAccepted`:** `bid_id`, `product_id`, `auction_id`, `amount`, `bidder_name`, `created_at`, `current_price`, `currency`, `bid_count`, `auction_end_at`, `status`, `extended` (true when anti-sniping extended the end).

| Situation | Response |
|---|---|
| anonymous | `401` |
| signed in without `BUYER` | `403` |
| missing/invalid CSRF token | `403 {"detail":"CSRF validation failed"}` |
| unknown, inactive or archived product | `404 {"detail":"Product not found"}` |
| fixed-price product | `409 {"detail":"This product is not an auction"}` |
| auction scheduled / ended / settled | `409 {"detail":"The auction has not started yet"}` / `{"detail":"The auction has ended"}` |
| bidder is the seller | `409 {"detail":"You cannot bid on your own listing"}` |
| amount below current price + increment (also when another bid committed first) | `409 {"detail":"Bid must be at least 251.00","current_price":"250.00","minimum_bid":"251.00"}` |
| zero, negative, non-numeric, more than two decimals, too large, extra body fields | `422` |

**Event stream** (`text/event-stream`): each event has an `id`, an `event` name and a JSON `data` payload. Names: `auction_started`, `bid_placed`, `auction_extended`, `auction_ended`, `auction_settled`. Every payload contains `event_id`, `type`, `product_id`, `auction_id`, `currency`, `current_price`, `bid_count`, `auction_end_at`, `status` and `timestamp`; `bid_placed` adds `bid {id, amount, bidder_name, created_at}`; `auction_settled` adds `has_winner`, `winning_amount`, `winner_name` and `settled_at`. A heartbeat comment is sent every 15 seconds. Events are published only after the database commit. There is no replay: `Last-Event-ID` is not honoured, because events are held only in process memory; clients must refetch `/auction` and `/bids` after reconnecting. Unknown or inactive products answer 404 before the stream starts.

### Cart, checkout and orders (BUYER only)

All endpoints require a signed-in account with the `BUYER` role (401 without a session, 403 for other roles). Changing requests also need the CSRF header. Request bodies reject unknown fields (422), so a client cannot send a price, total, user id or status.

| Method | Path | Purpose | Success |
|---|---|---|---|
| GET | `/api/cart` | Current cart with live prices and availability | 200 |
| POST | `/api/cart/items` | Add `{product_id, quantity}`; an existing product's quantity is increased | 200 (cart) |
| PATCH | `/api/cart/items/{item_id}` | Set `{quantity}` | 200 (cart) |
| DELETE | `/api/cart/items/{item_id}` | Remove one line | 200 (cart) |
| DELETE | `/api/cart` | Empty the cart | 200 (cart) |
| POST | `/api/checkout` | Turn the cart into one order | 201 (order) |
| POST | `/api/checkout/buy-now` | `{product_id, quantity}` becomes an order | 201 (order) |
| GET | `/api/checkout/auctions/{product_id}` | Whether the caller may buy this settled auction | 200 |
| POST | `/api/checkout/auctions/{product_id}` | Order the auction at the winning bid | 201 (order) |
| GET | `/api/orders` | Own orders, newest first (`page`, `page_size` 1–50, default 10) | 200 (page) |
| GET | `/api/orders/{order_id}` | One own order | 200 |
| POST | `/api/orders/{order_id}/pay` | Simulated payment | 200 (order) |
| POST | `/api/orders/{order_id}/cancel` | Cancel an order awaiting payment | 200 (order) |

**Cart response:** `items[]` (`id`, `product_id`, `title`, `image_url`, `currency`, `unit_price`, `quantity`, `line_total`, `available_stock`, `available`, `issue`), `item_count`, `subtotal`, `total`, `currency`, `can_checkout`. Unavailable lines are returned with `issue` set and are left out of the totals; `can_checkout` is true only when every line is available and the cart is not empty.

**Order response:** `id`, `order_number`, `status`, `payment_status`, `subtotal`, `total_amount`, `currency`, `is_auction_order`, `created_at`, `updated_at`, `paid_at`, `items[]` (`id`, `product_id` (null if the product was deleted), `product_title_snapshot`, `quantity`, `unit_price`, `line_total`, `currency`). Buyer and seller ids, the idempotency key and the payment provider reference are not exposed.

**`Idempotency-Key` header** (8–64 characters): **required** on `POST /api/checkout/buy-now` (missing or malformed gives 422), optional on `POST /api/checkout`. Retrying with the same key (same buyer) returns the original order with 201 and creates nothing new. Reusing a key for a *different* request (another product or quantity for Buy Now, or a cart that is not empty for checkout) returns 409. Auction checkout takes no key: the one-live-order rule makes it idempotent by itself (a repeat returns 409). Without a key, a repeated cart checkout finds the emptied cart and returns 409. Each intentional new Buy Now purchase uses a new key.

**Auction purchase status:** `{eligible, reason, amount, currency, order_id}`. `amount` and `order_id` are filled in only for the winning bidder.

**Payment request:**

```json
{ "amount": "48.00", "currency": "INR", "simulate": "SUCCESS" }
```

`amount` and `currency` must equal the stored order (otherwise 422); `simulate` is `SUCCESS` or `FAILURE`. This switch exists only because the payment is a mock. Success gives `status: CONFIRMED`, `payment_status: SUCCEEDED`. Failure gives `status: CANCELLED`, `payment_status: FAILED` and returns the stock. A repeated request on an order that is no longer awaiting payment is refused (409) with no side effects.

**Errors**

| Status | When |
|---|---|
| 401 / 403 | No session / not a buyer, missing or invalid CSRF, or a non-winner buying an auction |
| 404 | Product, cart line, auction or order not found; a draft, archived or inactive-category product (Buy Now and cart alike); another buyer's order; a product the caller may not see |
| 409 | A product in the cart became unavailable (archived, draft, inactive category), out of stock or fewer units than requested (`Only N in stock`), own listing, auction listing in the cart or Buy Now, empty cart, auction not settled or without a winner, an order for the auction already exists, order not awaiting payment, paid order cancelled, `Idempotency-Key` reused for a different request |
| 422 | Invalid quantity (below 1 or above 10 000), unknown field, bad `Idempotency-Key`, payment amount or currency mismatch |

### Static files
`GET /uploads/products/<uuid>.<jpg|png|webp>` — only this folder is exposed.

### AI foundation (ADMIN only; writes also need CSRF)
Every route returns `401` anonymously and `403` for buyers and sellers. Provider problems return `503` (not configured or transient) or `502` (rejected or unusable response) with a generic `detail`; keys and vendor messages are never returned.

| Method | Path | Description |
|---|---|---|
| GET | `/api/ai/status` | Provider and model names, `api_key_configured` (boolean), embedding dimensions, chunking and top-k settings, timeout and retries. No secrets |
| POST | `/api/ai/knowledge/documents` | `multipart/form-data`: `file` (`.txt`/`.md`, UTF-8), `source`, `title`, `audience`, `doc_type`, optional `category`, `status` (optional: a new document defaults to `DRAFT`; re-ingesting an existing one keeps its current status unless `status` is sent). Upsert by `source`. `201` when created, `200` otherwise. Body: `{"action":"created\|updated\|metadata_updated\|unchanged","document":{...},"warnings":[...]}`. `409` same text under another source; `413` over `AI_MAX_DOCUMENT_BYTES`; `415` other file types; `422` invalid or empty text, too many chunks |
| GET | `/api/ai/knowledge/documents` | Paginated (`page`, `page_size`); filters `audience`, `status` |
| GET | `/api/ai/knowledge/documents/{id}` | One document (metadata, version, chunk count); `404` if unknown |
| PATCH | `/api/ai/knowledge/documents/{id}` | Metadata only (`title`, `audience`, `doc_type`, `category`, `status`); publishing or archiving never re-embeds |
| DELETE | `/api/ai/knowledge/documents/{id}` | `204`; chunks are deleted with it |
| POST | `/api/ai/knowledge/search` | `{"query","audience","category?","doc_type?","top_k?"}` -> `{"results":[{chunk_id,document_id,source,title,audience,category,doc_type,content,score}]}`; `PUBLISHED` documents only; `top_k` above `RAG_MAX_TOP_K` or an empty/over-long query -> `422` |
| POST | `/api/ai/knowledge/ask` | Same body; returns `{"answer","insufficient_context","citations":[{chunk_id,source,title,quote}],"sources_considered","warnings"}`. With no relevant chunks the model is not called. An answer without valid citations, or citing anything not retrieved, is rejected (`502`). Both `search` and `ask` return `409` when published knowledge for the audience was embedded with a different model than the configured `EMBEDDING_MODEL` (re-ingest to fix) |

### Agents (LangGraph)
Buyer routes need the BUYER role, seller routes the SELLER role (anonymous `401`, wrong role `403`); `POST` and `DELETE` also need CSRF. A conversation belongs to its creator and to one agent: anyone else, or the other agent, gets `404`. Unknown body fields are `422`; messages are limited to `AI_MAX_QUERY_CHARS`.

| Method | Path | Description |
|---|---|---|
| POST | `/api/agents/search/chat` | Body `{"message","thread_id?"}` (omit `thread_id` to start a conversation). Returns `{thread_id,intent,message,products[],sources[],warnings[]}`. `products` are live catalogue cards (id, title, category, listing type, INR price or current bid, stock, auction status, bid count, specifications when comparing); `sources` are cited buyer-guide chunks |
| GET | `/api/agents/search/threads` | The caller's conversations, newest first |
| GET | `/api/agents/search/threads/{id}` | `{thread, messages[]}` |
| DELETE | `/api/agents/search/threads/{id}` | `204`; messages and checkpoints are deleted |
| POST | `/api/agents/listing/chat` | Body `{"message","thread_id?","product_id?"}` (`product_id` seeds the draft from the seller's own product to improve it; someone else's product is `404`). Returns `{thread_id,intent,message,draft,ready,missing[],errors[],sources[],warnings[]}`. Nothing is saved: `ready` means the draft passes the listing validation rules |
| GET | `/api/agents/listing/threads` | The caller's listing conversations |
| GET | `/api/agents/listing/threads/{id}` | `{thread, messages[], draft}` |
| DELETE | `/api/agents/listing/threads/{id}` | `204` |

Other statuses: `409` conversation busy (another request is running) or full (`AGENT_MAX_THREAD_MESSAGES`); `503` / `502` provider problems with a generic `detail`. A failed request leaves the conversation as it was.

## Examples

All write calls need the session cookie and the `X-CSRF-Token` header.

### Register and log in

`POST /api/auth/register`
```json
{"full_name": "Jane Seller", "email": "jane@example.com", "password": "CorrectHorse-9"}
```
`201 Created`
```json
{"message": "Registration successful",
 "user": {"id": "…", "full_name": "Jane Seller", "email": "jane@example.com",
          "is_active": true, "roles": ["BUYER"], "created_at": "…"}}
```
A body containing `roles` is rejected with `422`; a duplicate email returns `409 {"detail": "Email is already registered"}`.

`POST /api/auth/login` with `{"email": "...", "password": "..."}` returns `{"message": "Login successful", "user": {...}}` and sets the `access_token` (HttpOnly) and `csrf_token` cookies. Any failure is `401 {"detail": "Invalid email or password"}`.

### Create a fixed-price product (seller)

`POST /api/products`
```json
{
  "title": "Vintage Camera",
  "description": "A well kept film camera.",
  "category_id": "74c5bbb8-ae08-50b8-b2bc-cb00b2700fc0",
  "specifications": {"Brand": "Acme", "Year": 1975},
  "listing_type": "FIXED_PRICE",
  "price": "99.50",
  "stock": 3
}
```
`201 Created`
```json
{
  "id": "0b6c…", "title": "Vintage Camera", "slug": "vintage-camera-3f9a1c2e",
  "status": "DRAFT", "seller_id": "…",
  "category": {"id": "74c5…", "name": "Electronics", "slug": "electronics"},
  "listing_type": "FIXED_PRICE",
  "price": "99.50", "starting_price": null, "reserve_price": null, "buy_now_price": null,
  "stock": 3, "auction_start_at": null, "auction_end_at": null,
  "specifications": {"Brand": "Acme", "Year": 1975},
  "seller_name": "Jane Seller", "has_reserve_price": false,
  "images": [], "created_at": "…", "updated_at": "…",
  "description": "A well kept film camera."
}
```

### Create an auction

```json
{
  "title": "Antique Clock", "description": "Brass mantel clock.",
  "category_id": "…", "listing_type": "AUCTION",
  "starting_price": "100.00", "reserve_price": "150.00", "buy_now_price": "400.00",
  "auction_start_at": "2026-12-23T09:00:00Z", "auction_end_at": "2026-12-26T09:00:00Z",
  "stock": 1
}
```
Rules: `price` must be absent/null; reserve ≥ starting price; buy-now > starting price; end > start; datetimes must carry a timezone.

### Business-rule errors

| Request | Response |
|---|---|
| fixed price without `price` | `422 {"detail":"Fixed-price listings require a price"}` |
| fixed price with `starting_price` | `422 {"detail":"Fixed-price listings must not set: starting_price"}` |
| auction with `buy_now_price` ≤ `starting_price` | `422 {"detail":"buy_now_price must be above starting_price"}` |
| inactive/unknown category | `422 {"detail":"Category is not active"}` / `"Category does not exist"` |
| body contains `seller_id` | `422` (extra field forbidden) |
| `stock: 0` | `422` (must be ≥ 1) |
| publish an auction whose end is in the past | `422 {"detail":"Cannot publish an auction that has already ended"}` |
| `ARCHIVED` → `ACTIVE` | `422 {"detail":"Cannot change status from ARCHIVED to ACTIVE"}` |

### Publish / archive / restore

`PATCH /api/products/{id}` with `{"status": "ACTIVE"}` publishes (re-validates the whole listing).
`DELETE /api/products/{id}` archives. `PATCH … {"status":"DRAFT"}` restores an archived product to draft.

Allowed transitions: `DRAFT→ACTIVE|ARCHIVED`, `ACTIVE→DRAFT|ARCHIVED`, `ARCHIVED→DRAFT`.

### Switching listing type (PATCH must be consistent)

```json
{"listing_type": "AUCTION", "price": null, "starting_price": "50.00",
 "auction_start_at": "2026-12-23T09:00:00Z", "auction_end_at": "2026-12-26T09:00:00Z"}
```
Fields set to `null` are cleared. The merged result is validated; a half-converted product is rejected.

### Public catalogue

`GET /api/products?search=lamp&category=home-garden&min_price=20&sort_by=price_low_to_high&page=1&page_size=12`
```json
{
  "items": [{
    "id": "…", "title": "Smart LED Floor Lamp", "slug": "smart-led-floor-lamp-1a2b3c4d",
    "category": {"id": "…", "name": "Home & Garden", "slug": "home-garden"},
    "listing_type": "FIXED_PRICE", "price": "74.00", "starting_price": null,
    "buy_now_price": null, "currency": "INR", "stock": 5, "auction_end_at": null,
    "created_at": "…", "primary_image_url": "/uploads/products/f43b….png"
  }],
  "total": 1, "page": 1, "page_size": 12, "total_pages": 1
}
```
Empty result: `{"items":[],"total":0,"page":1,"page_size":12,"total_pages":0}`.
Page past the end: `items: []` with the real `total` and `total_pages`.

### Public product detail

`GET /api/products/{id}` — the card fields (except `primary_image_url`) plus `description`, `specifications`, `seller_name`, `has_reserve_price`, `auction_start_at`, `images[]`, `updated_at`. It deliberately **omits** `status`, `seller_id`, `reserve_price` and any seller email.

### Place a bid

`POST /api/products/{id}/bids` with header `X-CSRF-Token` and body `{"amount": "21500.00"}` →
```json
{
  "bid_id": "…", "product_id": "…", "auction_id": "…", "amount": "21500.00",
  "bidder_name": "Meera R.", "created_at": "2026-12-22T11:20:32.898112Z",
  "current_price": "21500.00", "currency": "INR", "bid_count": 5,
  "auction_end_at": "2026-12-22T17:19:25.124532Z", "status": "LIVE", "extended": false
}
```

### Auction state

`GET /api/products/{id}/auction`
```json
{
  "product_id": "…", "auction_id": "…", "status": "SETTLED", "currency": "INR",
  "starting_price": "1000.00", "current_price": "1001.00", "minimum_next_bid": "1002.00",
  "has_reserve_price": true, "buy_now_price": null,
  "auction_start_at": "…", "auction_end_at": "…", "bid_count": 1,
  "outcome": "RESERVE_NOT_MET", "winner": null, "settled_at": "…"
}
```

### Image upload

```
POST /api/products/{id}/images
Content-Type: multipart/form-data; boundary=…
X-CSRF-Token: …

file=@photo.png;type=image/png
```
`201` returns the full management product with `images`:
```json
"images": [{"id": "…", "image_url": "/uploads/products/4c1f….png", "display_order": 0, "is_primary": true}]
```
Failures: declared type not JPEG/PNG/WebP → `415`; bytes are not a valid image of those types → `415`; over limit → `413`; 8 images already → `409`; other seller's product → `404`; buyer → `403`.

Reorder: `PUT …/images/order` `{"image_ids": ["<id2>", "<id1>", "<id3>"]}` → product with images renumbered `0..n-1`.

### Category administration

```
POST /api/categories   {"name": "Home & Garden", "description": "…"}   → 201, slug "home-garden"
PATCH /api/categories/{id}   {"is_active": false}                       → 200
DELETE /api/categories/{id}                                            → 204, or 409 if products exist
```
