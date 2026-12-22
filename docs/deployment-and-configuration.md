# Deployment and configuration

The project currently targets **local development**. There is no production deployment pipeline yet; this page documents configuration and what would change for production.

## Environment variables (`.env` at the repository root)

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | `POSTGRES_PASSWORD` yes | `marketplace` | Used by Docker Compose to create the DB |
| `DATABASE_URL` | yes | – | `postgresql+asyncpg://user:pass@host:5432/db` |
| `TEST_DATABASE_URL` | for tests | – | Must end in `_test` |
| `CORS_ORIGINS` | no | `["http://localhost:5173"]` | JSON list of allowed browser origins |
| `JWT_SECRET_KEY` | yes | – | ≥ 32 chars; also signs CSRF tokens |
| `JWT_ACCESS_TOKEN_EXPIRE_MINUTES` | no | 30 | Session length |
| `COOKIE_SECURE` | no | false | **Set true behind HTTPS** |
| `COOKIE_SAMESITE` | no | lax | `lax`, `strict` or `none` (none requires secure) |
| `COOKIE_DOMAIN` | no | empty | Leave empty for host-only cookies |
| `UPLOAD_DIR` | no | `backend/uploads` | Root for uploaded files; images go to `<UPLOAD_DIR>/products` |
| `MAX_UPLOAD_BYTES` | no | 5242880 | Per-image size limit |
| `MAX_IMAGES_PER_PRODUCT` | no | 8 | Image cap per product |
| `AUCTION_MIN_BID_INCREMENT` | no | `1.00` | INR amount a bid must exceed the current price by; must be > 0, at most two decimals |
| `AUCTION_ANTI_SNIPE_WINDOW_SECONDS` | no | 120 | A valid bid this close to the end extends the auction; 0 disables extension; must be ≥ 0 |
| `AUCTION_ANTI_SNIPE_EXTENSION_SECONDS` | no | 120 | Length of each extension; must be > 0 |
| `AUCTION_WORKER_INTERVAL_SECONDS` | no | 5 | Pause between worker iterations; must be > 0 |
| `LLM_PROVIDER`, `LLM_MODEL`, `EMBEDDING_PROVIDER`, `EMBEDDING_MODEL`, `GEMINI_API_KEY` | no | `gemini`, built-in defaults, empty | AI provider and models. Empty models use `gemini-3.5-flash-lite` / `gemini-embedding-001`; without a key AI endpoints answer `503` and the rest of the application is unaffected |
| `LLM_TEMPERATURE`, `LLM_MAX_OUTPUT_TOKENS`, `AI_TIMEOUT_SECONDS`, `AI_MAX_RETRIES`, `AI_RETRY_BASE_DELAY_SECONDS` | no | `0.2`, `1024`, `30`, `2`, `0.5` | Generation and resilience limits |
| *(note)* | | | Changing `EMBEDDING_MODEL` requires re-ingesting every knowledge document; documents embedded with another model are excluded from retrieval. Changing `LLM_MODEL` needs only a restart |
| `EMBEDDING_DIMENSIONS`, `EMBEDDING_BATCH_SIZE`, `RAG_CHUNK_SIZE`, `RAG_CHUNK_OVERLAP`, `RAG_TOP_K`, `RAG_MAX_TOP_K`, `RAG_MIN_SCORE`, `RAG_MAX_CHUNKS_PER_DOCUMENT`, `AI_MAX_QUERY_CHARS`, `AI_MAX_DOCUMENT_BYTES`, `AI_MAX_CONTEXT_CHARS` | no | `768`, `32`, `800`, `100`, `4`, `10`, `0.0`, `150`, `1000`, `200000`, `6000` | Retrieval and input limits. `EMBEDDING_DIMENSIONS` must equal the `vector(768)` column width |

Frontend: `frontend/.env` → `VITE_API_BASE_URL` (default `http://localhost:8000/api`). Image URLs are built from this value by removing the trailing `/api`.

## Local run (summary; full steps in README)
```powershell
docker compose up -d db
cd backend; uv sync; uv run alembic upgrade head
uv run python -m app.db.demo seed          # optional demo data
uv run uvicorn app.main:app --reload --port 8000
cd ..\frontend; npm install; npm run dev    # http://localhost:5173
```

## Uploads and persistence
Uploaded files are stored on the machine running the backend. Because only PostgreSQL runs in Docker, `backend/uploads/` is already outside any container and persists between runs; it is git-ignored. **Back it up together with the database** — rows in `product_images` reference those files.

If the backend is containerised later, mount a persistent volume at the directory in `UPLOAD_DIR`:
```yaml
services:
  api:
    volumes:
      - product-uploads:/app/uploads
    environment:
      UPLOAD_DIR: /app/uploads
volumes:
  product-uploads:
```
(Illustrative; no `api` service exists yet.)

## Production checklist (not done yet)
1. HTTPS everywhere; `COOKIE_SECURE=true`; consider `COOKIE_SAMESITE=strict` if frontend and API share a site.
2. Strong unique `JWT_SECRET_KEY`; store secrets in a secret manager.
3. Serve the built frontend (`npm run build` → `dist/`) from a static host/CDN; point `CORS_ORIGINS` at it.
4. Put a reverse proxy in front of the API with a request-size limit (multipart bodies are spooled before our size check), rate limiting and TLS.
5. Move uploads to object storage (S3-compatible) and serve through a CDN; keep `image_url` as the stable contract.
6. Run `alembic upgrade head` as a release step, never `create_all`.
7. Disable `DEBUG`, configure logging/monitoring, back up PostgreSQL and uploads.
8. Run **one** application process. The auction worker and the SSE broadcaster live in process memory: with several uvicorn workers or replicas every process would run its own worker (harmless but wasteful, because settlement re-checks under row locks) and, more importantly, an event published in one process would never reach a browser connected to another. Scaling out needs a shared event channel (for example Redis pub/sub or PostgreSQL `LISTEN/NOTIFY`) and a single scheduled worker or leader election.
9. For the event stream, make the reverse proxy stream responses (disable response buffering; the stream sends `X-Accel-Buffering: no`) and allow long-lived idle connections (heartbeats arrive every 15 s).

## Auction worker and event stream
The worker is started and stopped by the FastAPI lifespan, so `uvicorn app.main:app` is all that is needed. It needs no separate process and no extra service. After a restart it continues from the database: auctions that ended while the application was down are settled on the first iteration. Application logs contain `Auction processing failed for product <id>` when one auction fails; it is retried on the next iteration.

## Agents

| Variable | Default | Meaning |
|---|---|---|
| `AGENT_MAX_PRODUCTS` | 8 | Products returned per answer |
| `AGENT_HISTORY_MESSAGES` | 12 | Earlier messages sent to the model as context |
| `AGENT_MAX_THREAD_MESSAGES` | 200 | Messages per conversation before `409` |
| `AGENT_RECURSION_LIMIT` | 12 | LangGraph step cap per message |
| `AGENT_LOCK_TIMEOUT_SECONDS` | 5 | Wait for a busy conversation before `409` |

Agents reuse the AI provider settings and need a published knowledge base for guides and guidelines (answers still work without it). Apply migration `0006` (`uv run alembic upgrade head`). To try them without a browser: `uv run python scripts/agents_live_smoke.py` runs both agents against the real model on the isolated `*_test` database.

## Migrations in practice
* Create after model changes: `uv run alembic revision --autogenerate --rev-id 0004 -m "message"`, then review the file by hand (autogenerate does not see CHECK-constraint changes and writes older typing style; run `ruff check --fix`).
* Apply: `uv run alembic upgrade head`. Verify no drift: `uv run alembic check`.
* Never edit an applied revision. Never run `downgrade` on the development database; test downgrades on `marketplace_test`.

## Orders

* **Migration `0004`** is additive (five new tables). Run `uv run alembic upgrade head` before starting the new backend.
* **No new settings, secrets or dependencies.** Payment is simulated in process; there are no gateway keys.
* **CORS:** `Idempotency-Key` is added to the allowed request headers. A frontend served from another origin works unchanged as long as that origin is in `CORS_ORIGINS`.
* **Production note:** the `simulate` field of the payment request exists only to exercise the mock. A deployment with a real gateway must remove it and replace `services/payment_provider.py`.
* **Unpaid orders** keep their stock reserved until paid or cancelled; there is no expiry job (see known limitations).
