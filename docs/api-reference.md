# API reference

Base URL (development): `http://localhost:8000`. Interactive docs: `/docs` (Swagger UI), `/openapi.json`.  Request and response examples are at the end of this document.

## Conventions

* **Format:** JSON, except image upload (`multipart/form-data`).
* **Authentication:** HttpOnly cookie `access_token` set by login. Send requests with credentials (`withCredentials: true` in Axios).
* **CSRF:** every state-changing authenticated request (`POST`, `PUT`, `PATCH`, `DELETE` other than login/register) must carry header `X-CSRF-Token` equal to the `csrf_token` cookie. The frontend adds it automatically (`services/api.ts`). Check order: authentication (401) → role (403) → CSRF (403 `CSRF validation failed`).
* **Errors:** domain errors are `{"detail": "<message>"}` with the status below. Request-validation errors (FastAPI/Pydantic) are `{"detail": [{"loc": [...], "msg": "...", "type": "..."}]}` with status 422.
* **Money:** decimal **strings** (`"99.50"`), 2 decimal places.
* **Timestamps:** ISO-8601 with offset (UTC). Request datetimes must include a timezone.
* **IDs:** UUIDs. A malformed UUID in the path → 422.

| Status | Meaning here |
|---|---|
| 401 | Not logged in / expired / revoked token |
| 403 | Wrong role, or missing/invalid CSRF token |
| 404 | Not found — **also** returned when a seller asks for another seller's product (so draft products cannot be discovered) |
| 409 | Duplicate name/slug, category still has products, image limit reached |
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
| PATCH | `/api/products/{id}` | SELLER (owner) / ADMIN + CSRF | Partial update incl. `status`; absent fields unchanged, explicit `null` clears optional fields |
| DELETE | `/api/products/{id}` | SELLER (owner) / ADMIN + CSRF | **Archives** (status `ARCHIVED`), returns the product; idempotent |

### Product images (SELLER owner / ADMIN, CSRF)
| Method | Path | Description |
|---|---|---|
| POST | `/api/products/{id}/images` | 201; multipart field `file`; returns the full product. First image becomes primary |
| PUT | `/api/products/{id}/images/order` | Body `{"image_ids":[...]}` — must list every image exactly once |
| PUT | `/api/products/{id}/images/{image_id}/primary` | Make this image primary |
| DELETE | `/api/products/{id}/images/{image_id}` | 204; removes row and file; promotes the next image if the primary was removed |

### Static files
`GET /uploads/products/<uuid>.<jpg|png|webp>` — only this folder is exposed.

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
    "buy_now_price": null, "stock": 5, "auction_end_at": null,
    "created_at": "…", "primary_image_url": "/uploads/products/f43b….png"
  }],
  "total": 1, "page": 1, "page_size": 12, "total_pages": 1
}
```
Empty result: `{"items":[],"total":0,"page":1,"page_size":12,"total_pages":0}`.
Page past the end: `items: []` with the real `total` and `total_pages`.

### Public product detail

`GET /api/products/{id}` — the card fields (except `primary_image_url`) plus `description`, `specifications`, `seller_name`, `has_reserve_price`, `auction_start_at`, `images[]`, `updated_at`. It deliberately **omits** `status`, `seller_id`, `reserve_price` and any seller email.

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
