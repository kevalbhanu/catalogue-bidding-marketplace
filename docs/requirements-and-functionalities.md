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
| 3.20 | `/products/:productId` | Gallery, specs, price/auction timing, unavailable state | ✅ |
| 3.21 | `/seller/products` | Dashboard: list, status filter, archive, edit, view | ✅ |
| 3.22 | `/seller/products/new`, `/seller/products/:id/edit` | Create/edit form with conditional fields, validation, image manager, save draft / publish | ✅ |
| 3.23 | `/login`, `/register` | Minimal sign-in and registration pages (the seller area requires sign-in) | ✅ |

### Developer tooling
| # | Functionality | Status |
|---|---|---|
| 3.24 | `python -m app.db.demo seed` — 5 categories, 33 demo products (idempotent) | ✅ |
| 3.25 | `python -m app.db.demo reset` — deletes only demo-seller products | ✅ |
| 3.26 | `python -m app.db.demo grant-role EMAIL ROLE` — dev-only role grant | ✅ |

## Not implemented (do not claim these)

🕓 Bid placement, bid history, highest-bid calculation, auction timers/SSE, anti-sniping, settlement · 🕓 cart, buy-now transactions, checkout, orders, payments · 🕓 Gemini, LangChain/LangGraph, AI search/assistant · 🕓 admin UI for categories (the API exists; there is no screen) · 🕓 password reset, email verification, rate limiting.
