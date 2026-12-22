# Architecture

## 1. Modular monolith

One FastAPI process, one PostgreSQL database, one separate React SPA. Backend layers have one job each:

| Layer | Location | Responsibility |
|---|---|---|
| Router | `app/modules/<module>/router.py`, `app/api/routes/` | HTTP only: parse request, map domain errors to status codes, set cookies |
| Service | `app/services/` | Business rules and **transaction boundaries** (commit/rollback) |
| Repository | `app/repositories/` | SQL via async SQLAlchemy; never commits |
| Models | `app/models/` | Typed SQLAlchemy 2 mappings |
| Core | `app/core/` | Settings, security primitives (hashing, JWT), FastAPI dependencies |

Dependencies point one way: router → service → repository → models. `app/core/dependencies.py` is the only place that turns a cookie into a `User`.

## 2. Database model

```
users 1 ──< user_roles >── 1 roles
```

- `users`: `id` (UUID, generated in Python), `email` (unique, lowercase), `full_name`, `hashed_password`, `is_active`, `token_version`, `created_at`, `updated_at` (timestamptz, UTC).
- `roles`: `id`, `name` (unique: `BUYER`, `SELLER`, `ADMIN`), `description`.
- `user_roles`: composite PK `(user_id, role_id)` (so duplicates are impossible); both FKs `ON DELETE CASCADE`.

A user may hold several roles at once. There is deliberately no `role` column on `users`. The migration also runs `CREATE EXTENSION IF NOT EXISTS vector` (pgvector) in preparation for embeddings; nothing uses it yet.

## 3. Authentication flow

1. `POST /api/auth/register`: validate (extra fields such as `roles` are rejected with 422), normalize email, hash with Argon2id, insert the user, assign `BUYER` in trusted service code, commit. A duplicate email, including a lost race on the unique index, becomes `409`.
2. `POST /api/auth/login`: look up the user, verify the password (against a dummy hash when the email is unknown, to even out timing), require `is_active`, issue a JWT. Every failure returns the same `401 Invalid email or password`.
3. The server sets two cookies: `access_token` (HttpOnly JWT) and `csrf_token` (readable by JS). The JWT is never in the JSON body.
4. `POST /api/auth/logout` increments `users.token_version` atomically, which invalidates all tokens issued earlier, and clears both cookies.

Argon2 hashing/verification runs in a worker thread (`asyncio.to_thread`) so it does not block the event loop.

## 4. JWT validation flow

Claims: `sub` (user UUID), `exp`, `iat`, `jti`, `ver` (token version). HS256, secret from `JWT_SECRET_KEY` (min 32 chars, no default), lifetime from `JWT_ACCESS_TOKEN_EXPIRE_MINUTES` (default 30).

`get_current_user` → read `access_token` cookie → `decode_access_token` (algorithm pinned to HS256, all five claims required, `alg: none`/other algorithms rejected, `sub` must be a UUID, `ver` an int) → load user → require `is_active` and `user.token_version == ver`. Any failure is a generic `401 Not authenticated`.

## 5. Role authorization flow

`require_roles("SELLER", "ADMIN")` returns a dependency that authenticates first (401 if that fails), then allows the request if the user holds **at least one** listed role, else `403`. Roles are loaded together with the user (`lazy="selectin"`), so authorization adds no per-request query.

Roles other than `BUYER` can only be granted by trusted backend code (`user_repository.assign_role`). No public endpoint does it yet; admin tooling is a later phase.

## 6. Cookie and CSRF strategy

- `access_token`: `HttpOnly`, `Path=/`, `Max-Age` = token lifetime, `Secure` / `SameSite` / `Domain` from settings. `SameSite=none` is refused unless `COOKIE_SECURE=true`.
- CSRF uses a **signed, session-bound double-submit cookie**: the token is `<exp>.<nonce>.<HMAC-SHA256(secret, jti|exp|nonce)>`, so a cookie planted from a sibling subdomain cannot be forged and a token from another session never matches the JWT `jti`; it expires with the JWT. The server issues a `csrf_token` cookie (not HttpOnly, otherwise JS could not echo it). State-changing authenticated requests must send the same value in the `X-CSRF-Token` header. The server compares the two with `secrets.compare_digest`. The token is independent of the JWT.
- `GET /api/auth/csrf` (requires the access cookie) issues a fresh token for the current session. Use it when the SPA cannot read the cookie, such as a frontend and API on different sites.
- Enforced today on `POST /api/auth/logout`. Every future authenticated `POST/PUT/PATCH/DELETE` must add the `verify_csrf` dependency.
- CORS: only origins in `CORS_ORIGINS`, `allow_credentials=True` (never `*`), and `X-CSRF-Token` is an allowed header.

**Future React client:** create the Axios instance with `withCredentials: true` (already done), call `fetchCsrfToken()` from `src/services/auth.ts` once after login/app start, keep the value in memory and send `X-CSRF-Token: <token>` on non-GET requests. Never put the JWT in `localStorage`. Browser `EventSource` sends cookies with `withCredentials: true`, so the future SSE endpoint can use the same `get_current_user` dependency.

## 7. Security limitations and future improvements

- No rate limiting or lockout on login/register (brute force and enumeration by registration `409` are possible).
- No email verification or password reset.
- Logout invalidates **all** sessions of the user (single `token_version`), not just the current device.
- CSRF token is not rotated per request and is reusable within a session until it expires; an XSS on the origin defeats any CSRF defence.
- No refresh tokens; users re-login every 30 minutes.
- Passwords have length limits (8–128) but no breached-password check.
- JWT secret rotation is not supported (single key).
- No audit log of authentication events.
