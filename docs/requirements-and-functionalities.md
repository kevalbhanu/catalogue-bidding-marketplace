# Requirements and functionalities

Status legend: ✅ implemented and covered by automated tests (frontend behaviour: type-checked and linted, not unit-tested), 🕓 planned (not implemented).

## Foundation

| # | Functionality | Status | Where |
|---|---|---|---|
| 1.1 | Root endpoint `GET /` | ✅ | `backend/app/main.py` |
| 1.2 | Health endpoint `GET /api/health` (checks DB) | ✅ | `backend/app/api/routes/health.py` |
| 1.3 | PostgreSQL 16 + pgvector via Docker Compose | ✅ | `docker-compose.yml` |
| 1.4 | React landing page with live API-status badge | ✅ | `frontend/src/pages/LandingPage.tsx`, `components/ApiStatusBadge.tsx` |

## Authentication and RBAC

| # | Functionality | Status |
|---|---|---|
| 2.1 | Registration (always `BUYER`; unknown fields such as `roles` → 422) | ✅ |
| 2.2 | Login → HttpOnly `access_token` JWT cookie + readable signed `csrf_token` cookie | ✅ |
| 2.3 | Logout revokes **all** the user's tokens (`token_version` increment) | ✅ |
| 2.4 | `GET /api/auth/me` | ✅ |
| 2.5 | `require_roles(...)` authorization dependency | ✅ |
| 2.6 | CSRF protection (signed, session-bound double-submit) | ✅ |

Details: [authentication-and-security.md](authentication-and-security.md).

## Product catalogue

### Categories
| # | Functionality | Who | Status |
|---|---|---|---|
| 3.1 | List active categories (ordered by name), get one by slug | public | ✅ |
| 3.2 | Create / update / delete categories; list all including inactive | admin | ✅ |
| 3.3 | Unique name (case-insensitive) and unique slug; slug auto-generated and normalised | — | ✅ |
| 3.4 | A category that still has products cannot be deleted (409) | — | ✅ |
| 3.5 | Inactive categories are hidden from public lists/filters and cannot receive new products | — | ✅ |

### Products
| # | Functionality | Who | Status |
|---|---|---|---|
| 3.6 | Create product (always starts as `DRAFT`; owner = logged-in seller) | seller | ✅ |
| 3.7 | Two listing types: `FIXED_PRICE` and `AUCTION`, each with its own required/forbidden fields | — | ✅ |
| 3.8 | Edit own product (partial update); admin edits any | seller/admin | ✅ |
| 3.9 | Status lifecycle `DRAFT → ACTIVE → ARCHIVED` with validated publishing | seller/admin | ✅ |
| 3.10 | "Delete" archives (soft delete, idempotent) | seller/admin | ✅ |
| 3.11 | Seller's own product list with status filter and pagination | seller | ✅ |
| 3.12 | Management detail (includes status, reserve price, seller id) | owner/admin | ✅ |
| 3.13 | Public catalogue: active products in active categories only | public | ✅ |
| 3.14 | Search title/description, category, listing type, price range, 5 sort modes, pagination | public | ✅ |
| 3.15 | Public product detail (no private seller data, no reserve price) | public | ✅ |

### Images
| # | Functionality | Status |
|---|---|---|
| 3.16 | Upload JPEG/PNG/WebP (content verified, ≤ 5 MB, ≤ 8 per product, UUID filenames) | ✅ |
| 3.17 | Set primary image, reorder, delete (files removed from disk) | ✅ |
| 3.18 | Static serving of only `/uploads/products` | ✅ |

### Frontend
| # | Route | Functionality | Status |
|---|---|---|---|
| 3.19 | `/products` | Grid, search, filters, sort, pagination, loading/empty/error states (filters live in the URL) | ✅ |
| 3.20 | `/products/:productId` | Gallery, specs, price (fixed) or the auction panel (auctions), unavailable state | ✅ |
| 3.21 | `/seller/products` | Dashboard: list, status filter, archive, edit, view | ✅ |
| 3.22 | `/seller/products/new`, `/seller/products/:id/edit` | Create/edit form with conditional fields, validation, image manager, save draft / publish | ✅ |
| 3.23 | `/login`, `/register` | Minimal sign-in and registration pages (the seller area requires sign-in) | ✅ |

### Currency
| # | Functionality | Status |
|---|---|---|
| 3.30 | All prices are INR: `products.currency` (`CHECK currency = 'INR'`), `currency` in product and auction payloads, `en-IN` rupee formatting in the UI | ✅ |

### Developer tooling
| # | Functionality | Status |
|---|---|---|
| 3.24 | `python -m app.db.demo seed` — 5 categories, 33 demo products, 6 demo auctions with bid history (idempotent) | ✅ |
| 3.25 | `python -m app.db.demo reset` — deletes only demo-seller products | ✅ |
| 3.26 | `python -m app.db.demo grant-role EMAIL ROLE` — dev-only role grant | ✅ |

## Auctions

| # | Functionality | Status |
|---|---|---|
| 4.1 | `auctions` (one per auction product) and `bids` tables; migration `0003` backfills existing auction products | ✅ |
| 4.2 | Lifecycle `SCHEDULED → LIVE → ENDED → SETTLED`, derived from the product's start/end times | ✅ |
| 4.3 | `POST /api/products/{id}/bids`: BUYER role, CSRF, ACTIVE auction product, live auction, not the seller | ✅ |
| 4.4 | Minimum bid = current price + `AUCTION_MIN_BID_INCREMENT` (Decimal arithmetic); too-low response includes `current_price` and `minimum_bid` | ✅ |
| 4.5 | Concurrent bids serialised by `SELECT … FOR UPDATE` on the product, then auction, row | ✅ |
| 4.6 | Anti-sniping extension in the bid transaction (configurable window and extension) | ✅ |
| 4.7 | `GET /api/products/{id}/auction` (public state; reserve price never exposed) and paginated `GET /api/products/{id}/bids` (masked bidder names) | ✅ |
| 4.8 | Idempotent settlement: highest bid wins if the reserve is met; no winner otherwise | ✅ |
| 4.9 | Background worker starts, ends and settles due auctions; restart-safe | ✅ |
| 4.10 | `GET /api/products/{id}/auction/events` (SSE): `auction_started`, `bid_placed`, `auction_extended`, `auction_ended`, `auction_settled`, published only after commit | ✅ |
| 4.11 | Pricing and schedule of an auction are frozen once it has bids or is settled | ✅ |
| 4.12 | Product page auction panel: status, current price, minimum bid, countdown, bid form, bid history, result, live-update indicator | ✅ (browser-verified manually; no frontend unit tests) |

## Not implemented (do not claim these)

🕓 a real payment gateway (payment is simulated), refunds, shipping and addresses, taxes and discounts, order expiry, seller order management · 🕓 the auction `buy_now_price` as a purchase shortcut (it is displayed only) · 🕓 event delivery across several processes · 🕓 bid notifications by email · 🕓 Gemini, LangChain/LangGraph, AI search/assistant · 🕓 admin UI for categories (the API exists; there is no screen) · 🕓 password reset, email verification, rate limiting.

## Cart, checkout and orders

* **Cart** (BUYER only): one persistent cart per user, stored in the database. It holds product ids and quantities only; prices are read live from the catalogue. Add, change quantity, remove and clear. Adding the same product again merges the quantity. Each line reports whether it can be bought now (`available`, `issue`); the cart is checkout-ready only when every line is.
* **Purchasable products:** fixed-price, `ACTIVE`, in an active category, in stock, not owned by the buyer. Auction listings are never added to a cart or bought with Buy Now.
* **Buy Now:** a single fixed-price product and quantity becomes an order directly, without touching the cart.
* **Checkout:** converts the cart into one order. Every line is re-validated at that moment against current price, status and stock; one failing line rejects the whole checkout and nothing changes.
* **Auction winner checkout:** the winner of a `SETTLED` auction with a winning bid can create an order for the winning amount (quantity 1). Everyone else is refused.
* **Orders:** a buyer lists (paginated, newest first) and views only their own orders. Order lines are snapshots (title, unit price, quantity, line total) and do not change when the product changes or is deleted.
* **Payment (simulated):** a buyer pays an order that is awaiting payment. There is no real gateway and no card data; the request names the outcome to simulate. Success confirms the order. Failure cancels it and returns the stock.
* **Cancel:** a buyer can cancel an order that is still awaiting payment; the stock is returned.
* **Stock:** reserved (deducted) when the order is created and returned exactly once if the order is cancelled or its payment fails.
* **Money:** `Decimal` / `NUMERIC(12,2)` throughout, INR only. The server computes every price and total; clients cannot supply them.
* **Retries:** Buy Now requires an `Idempotency-Key` header and cart checkout accepts one; a retry with the same key returns the original order instead of creating another, and reusing a key for a different request is refused (409).
* **Frontend:** cart and order pages for BUYER users, purchase controls on the product page, and a winner-only "Complete purchase" action on settled auctions.
