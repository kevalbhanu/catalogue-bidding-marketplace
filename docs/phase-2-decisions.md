# Phase 2 design decisions

| Decision | Rationale |
|---|---|
| Many-to-many `users`/`roles` via `user_roles` | A person can be buyer and seller at once; avoids a schema change later. |
| Registration schema forbids unknown fields (`extra="forbid"`) | A `roles` field is rejected (422) rather than silently ignored, so privilege escalation attempts are visible. `BUYER` is assigned only in service code. |
| JWT in an HttpOnly cookie, not `localStorage` | JS (and XSS) cannot read it; browser `EventSource` for the planned SSE endpoint sends cookies automatically. |
| `token_version` claim checked against the DB | Gives real logout/"revoke all sessions" with stateless tokens at the cost of one user lookup per request (which is needed anyway for `is_active`). |
| Atomic `UPDATE ... SET token_version = token_version + 1` | Concurrent logouts cannot lose an increment. |
| `JWT_SECRET_KEY` required, ≥32 chars, held as `SecretStr` | HS256 needs a strong key; no default means no insecure fallback; validation errors hide inputs. |
| Algorithm pinned to HS256 and five claims required on decode | Prevents `alg` confusion / `alg: none` and tokens missing `ver`/`jti`. |
| Argon2id via pwdlib, run in a thread | Strong, salted, tunable hash; keeps the event loop responsive. |
| Dummy-hash verification for unknown emails | Reduces login timing differences that reveal registered emails. |
| Generic 401 for every login failure (including inactive users) | No account enumeration through login. |
| Signed, JWT-`jti`-bound double-submit CSRF cookie + header, constant-time compare | No server-side state, no extra framework. Needed because the JWT cookie is sent automatically by browsers. |
| CSRF dependency declared after `CurrentUser` on logout | Anonymous callers get 401 (not 403) and CSRF is only evaluated for real sessions. |
| Repositories never commit | The service owns the transaction, so register (insert user + assign role) is atomic. |
| `lazy="selectin"` for `User.roles` | Roles come in one extra batched query, no N+1, and no implicit lazy IO (which fails in async). |
| Roles seeded in the migration (`ON CONFLICT DO NOTHING`) | Every environment, including a fresh test DB, has the roles after `upgrade head`; re-running is harmless. `app/db/seed.py` offers the same idempotent seed as code. |
| Constraint naming convention on `Base.metadata` | Stable, explicit constraint names make migrations/downgrades predictable. |
| Separate `marketplace_test` DB, guarded in `conftest.py` | Tests run against real PostgreSQL (unique constraints, pgvector, cascades). The suite aborts unless `TEST_DATABASE_URL` ends in `_test` and differs from `DATABASE_URL`; it also forces the app's own settings to the test DB. Only `TRUNCATE users CASCADE` on that DB is ever run. |
| Role-protected routes exist only inside tests | No admin/seller endpoints ship before they are designed. |
| Migration downgrade keeps the `vector` extension | `CREATE EXTENSION IF NOT EXISTS` cannot tell whether we created it; dropping a possibly shared extension is unsafe. |
