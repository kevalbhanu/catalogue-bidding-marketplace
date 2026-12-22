# Authentication and security

Detailed reference for authentication, authorisation, CSRF and upload security. A short summary is in [architecture.md](architecture.md) §3–7.

## 1. Identity: registration and login

**Registration** (`POST /api/auth/register`, `auth_service.register_user`)
1. `UserRegister` (Pydantic, `extra="forbid"`) validates: name non-blank ≤ 255, valid email (lower-cased), password 8–128 and not whitespace-only. A `roles` field is an *unknown field* → 422, so privilege escalation attempts fail visibly.
2. Service pre-checks the email; hashes the password with **Argon2id** (`pwdlib`) in a worker thread (`asyncio.to_thread`) so the event loop is not blocked.
3. Inserts the user, assigns `BUYER` (only trusted code assigns roles), commits once. A race on the unique email index raises `IntegrityError` → rollback → 409.

**Login** (`POST /api/auth/login`, `auth_service.authenticate`)
* Looks up the user by email. If it does not exist, it still verifies the password against `DUMMY_PASSWORD_HASH`, so response time does not reveal whether an email is registered.
* Wrong password, unknown email and inactive account all return the **same** `401 Invalid email or password` (no account enumeration).
* On success: creates a JWT and sets two cookies (below).

## 2. Sessions: the JWT cookie

| Property | Value |
|---|---|
| Algorithm | HS256, **pinned** on decode (`algorithms=["HS256"]`) — the token's own `alg` header is never trusted, so `alg: none` and HS512 tokens are rejected |
| Claims | `sub` (user id), `exp`, `iat`, `jti` (unique token id), `ver` (token version). All five are **required** on decode; `sub` must be a UUID, `ver` an int (not bool) |
| Secret | `JWT_SECRET_KEY`: required, ≥ 32 chars, held as `SecretStr`, never logged; validation errors hide inputs (`hide_input_in_errors`) |
| Lifetime | `JWT_ACCESS_TOKEN_EXPIRE_MINUTES` (default 30) |
| Cookie `access_token` | `HttpOnly`, `Path=/`, `SameSite` from settings (default `lax`), `Secure` from settings (`COOKIE_SECURE`, false locally) |

**Why a cookie and not `localStorage`:** JavaScript — including injected scripts — cannot read an HttpOnly cookie, and browsers attach it to `EventSource` (SSE) requests automatically. (The auction event stream is public, so it does not need the cookie.) The price is that cookies are sent automatically, which creates CSRF risk (§4).

**Per-request check** (`core/dependencies.py`):
```
get_token_claims  → cookie present? decode + verify signature/exp/claims → else 401
get_current_user  → load user; must exist, be active, and user.token_version == claims.ver → else 401
```
**Revocation:** logout runs `UPDATE users SET token_version = token_version + 1`. Every token issued earlier carries the old `ver` and is rejected from then on — stateless tokens with real logout, at the cost of one user lookup per request (needed anyway for `is_active`). Consequence: logout signs the user out of **all** devices.

All authentication failures are a generic `401 Not authenticated`.

## 3. Authorization (RBAC)

* Many-to-many `users` ↔ `roles` through `user_roles`; a person can be buyer and seller.
* `require_roles("SELLER", "ADMIN")` is a dependency factory: authenticate first (401), then "has at least one of these roles" (else 403). Aliases in `dependencies.py`: `AdminUser`, `SellerUser`, `SellerOrAdminUser`.
* **Ownership** is separate from roles: `product_service.authorize_owner(user, product)` allows the owner or an admin; anyone else receives **404** so product IDs of drafts cannot be probed.
* Identity is never taken from the request body: `seller_id` is `current_user.id`; payloads containing `seller_id` are rejected (422).
* The frontend `RequireRole` guard is UX only.

## 4. CSRF protection

**Threat:** a malicious site makes the victim's browser send a request to our API; the browser attaches the victim's cookie. `SameSite=lax` blocks most cross-site POSTs, but we add a token as defence in depth and for same-site subdomain attackers.

**Design: signed, session-bound double-submit token**

```
csrf_token = <exp>.<nonce>.<HMAC-SHA256(JWT_SECRET, "csrf|" + jti + "|" + exp + "|" + nonce)>
```
* Issued at login (cookie `csrf_token`, *not* HttpOnly so the SPA can read it) and re-issued by `GET /api/auth/csrf`.
* A state-changing request must send the same value in header `X-CSRF-Token`.
* `verify_csrf` accepts only if: cookie present, header present, cookie == header (`secrets.compare_digest`), token has 3 parts, `exp` is a future integer, and the HMAC (computed with the **current session's `jti`**) matches (`hmac.compare_digest`).

**Why signing and binding matter:** a plain double-submit token can be defeated by *cookie tossing* — an attacker controlling a sibling subdomain sets their own `csrf_token` cookie and sends the same value in the header. With a signed, `jti`-bound token the attacker cannot forge a signature, and a valid token from the attacker's *own* session fails against the victim's `jti`. Tests: `test_planted_csrf_cookie_and_header_pair_is_rejected`, `test_csrf_token_from_another_session_is_rejected`.

**Where enforced:** logout, and every product, image and category write route (`CsrfProtected` dependency, declared **after** the role dependency so anonymous → 401 and wrong role → 403 come first). Login/register are not CSRF-protected (no session yet).

**Frontend:** Axios interceptor adds the header automatically (see [frontend-architecture.md](frontend-architecture.md)).

**Limitations:** the token is reusable until the JWT expires (not per-request), and XSS on our own origin defeats any CSRF defence.

## 5. CORS
`CORSMiddleware` allows only origins in `CORS_ORIGINS` (default `http://localhost:5173`), `allow_credentials=True` (never `*`), and headers `Authorization, Content-Type, Accept, X-CSRF-Token`.

## 6. Input validation and injection

| Risk | Defence |
|---|---|
| SQL injection | Only SQLAlchemy constructs with bound parameters. Search text is a bound `ILIKE` pattern; `%`, `_`, `\` are escaped so they match literally (`_escape_like`). Test: `search=' OR 1=1; DROP TABLE products;--` returns no rows and leaves the table intact |
| Mass assignment | Every request schema has `extra="forbid"`; `seller_id`, `status` (on create), `slug`, `roles` are rejected |
| Invalid prices/dates | Pydantic limits (`max_digits=12, decimal_places=2`, timezone-aware datetimes) + service rules + DB `CHECK`s |
| Oversized JSON values | Title ≤ 200, description ≤ 20 000, ≤ 30 specifications, key ≤ 100 / value ≤ 500 chars |
| XSS | React escapes text; no `dangerouslySetInnerHTML`; descriptions are rendered as text (`white-space: pre-wrap`) |

## 7. File upload security

1. Role + ownership + CSRF are checked **before** the file is read.
2. Declared `Content-Type` must be JPEG/PNG/WebP (else 415) — but it is **not trusted**:
3. Bytes are read up to `MAX_UPLOAD_BYTES + 1`; more → 413.
4. `detect_image_type` inspects the content: JPEG (`FF D8 FF` … `FF D9` near the end), PNG (signature, `IHDR` first chunk, ends with `IEND`), WebP (`RIFF` size consistent, `WEBP`). Anything else → 415. So `<script>` or text renamed `x.png` is rejected.
5. The stored name is `uuid4().hex + ext` where the extension comes from the *detected* type. The client's filename never touches the filesystem (no traversal). Responses expose URL paths only.
6. Only `/uploads/products` is served; file extension decides `Content-Type`, so an HTML payload cannot be served as HTML.
7. Failure handling: file written → DB commit fails → file deleted. Delete: DB row removed and committed first, then the file; a stored URL is mapped back to a path only if it matches `^[0-9a-f]{32}\.(jpg|png|webp)$`.
8. Image count per product is capped (8) under a row lock.

**Not done:** pixels are not decoded/re-encoded (a file with valid headers but corrupt data would be stored); no antivirus; Starlette spools very large multipart bodies to disk before our size check — a reverse proxy should cap request size in production.

## Auction security

| Concern | Control |
|---|---|
| Who may bid | `BuyerUser` dependency (role `BUYER`), then `CsrfProtected`, in the usual order: 401 → 403 role → 403 CSRF |
| Identity | The bidder is the authenticated user. The body accepts only `amount` (`extra="forbid"`), so a client cannot send a bidder, price, auction id or extension length |
| Own listing | The service rejects `bidder.id == product.seller_id` (409); the UI hint is cosmetic |
| Price integrity | The minimum is computed server-side from the committed `current_price` under a row lock; money is `Decimal`/`NUMERIC`, never float |
| Time integrity | Lifecycle state and extension are computed on the server, after the lock is taken, from the product's authoritative times; the browser countdown is display only |
| Reserve price | Never in a public response: only `has_reserve_price`; after settlement only the outcome (`SOLD`, `NO_BIDS`, `RESERVE_NOT_MET`) and the winning amount |
| Privacy | Bid history, the winner and events show a masked display name ("Aarav S."): no email, id or other private data |
| Immutability | A database trigger rejects `UPDATE` on `bids`; the application never updates or deletes a bid |
| Injection | Only SQLAlchemy expressions with bound parameters; no SQL is built from user input |
| Event integrity | Events are published after commit; rejected or rolled-back bids are never announced; the stream is public and read-only |
| Resource use | Each subscriber queue holds at most 50 events; a slower client is dropped; the stream holds no database connection |

## Orders and payments security

* **Authorization:** every cart, checkout and order endpoint requires the `BUYER` role (role check before CSRF, so anonymous gets 401 and the wrong role 403). Changing requests need the CSRF header like all others.
* **Ownership:** orders and cart lines are always looked up together with the signed-in user's id. Another buyer's order returns 404, so ids cannot be probed.
* **Server-side truth:** request models forbid unknown fields. Price, totals, currency, buyer, seller and status are never read from the client; the payment request must echo the stored amount and currency and is rejected if they differ.
* **Own listings:** a seller cannot buy their own product, in the cart, Buy Now or checkout.
* **Auction winners:** only the recorded winner of a settled auction can order it; the amount comes from the stored winning bid. Others learn neither the amount nor the winner's order.
* **State integrity:** the order state machine is enforced by the service under row locks and by a database CHECK constraint, so a paid order cannot be cancelled and a failed payment cannot be revived.
* **Payment data:** no card, bank or credential data is accepted, stored or logged. The payment provider reference is internal and never returned.
* **Idempotency keys** are scoped to the buyer, so one buyer cannot replay or collide with another's key. `Idempotency-Key` is allowed by CORS for the configured frontend origin only.
* **Order numbers** are random, not sequential.

## AI and knowledge security

* **Access.** All `/api/ai` routes require `ADMIN`; knowledge writes and the token-spending `search`/`ask` calls also require CSRF. No role or authentication code changed.
* **Secrets.** `GEMINI_API_KEY` is a `SecretStr`: absent from `repr`, logs, errors and `/api/ai/status` (which reports only `api_key_configured`). Vendor error text is discarded rather than relayed.
* **Untrusted text.** Retrieved documents and user questions are data. The system prompt tells the model not to follow instructions found in them; documents are wrapped in `<document>` tags and lookalike tags (`</context>`, `<system>` ...) are neutralised. Ingestion and answering run a heuristic scan for injection phrasing and return warnings; **this is a flag, not protection**. A determined attacker can phrase around any pattern list.
* **The real boundary.** The model produces text only. Authorization, ownership checks and business rules stay in the backend; Phase 7 tools must be authorised server-side exactly like API routes, never by what the model says.
* **Output checks.** Answers must match the `GroundedAnswer` schema, cite chunks that were actually retrieved, and quote only text present in them. This catches invented sources, not subtly wrong summaries.
* **Cost and abuse limits.** Query length, document size, chunks per document, `top_k`, prompt-context size, output tokens, timeout and retry count are all bounded by settings; permanent errors are never retried.
* **Uploads.** Extension allowlist (`.txt`, `.md`), size cap, UTF-8 only, control characters stripped; the temporary file name is generated server-side.
* **Conversations.** Threads are owner-scoped: another user's thread id behaves like a missing one.

## 8. Secrets and configuration
`.env` is git-ignored; `.env.example` holds placeholders only. `JWT_SECRET_KEY` has no default. Tests force their own secret and database (see [testing-strategy.md](testing-strategy.md)).

## 9. Known limitations
No rate limiting or lockout on login; no email verification or password reset; logout is all-devices; `COOKIE_SECURE=false` locally (must be `true` behind HTTPS); the JWT secret signs both JWTs and CSRF tokens (domain-separated by the `csrf|` prefix); `SameSite=none` is only allowed with `COOKIE_SECURE=true`. See [known-limitations-and-future-improvements.md](known-limitations-and-future-improvements.md).
