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
| `LLM_*`, `EMBEDDING_*`, `GEMINI_API_KEY` | no | – | Placeholders for planned AI features; unused |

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
8. Run multiple uvicorn workers; the app holds no in-process state (sessions are JWTs, files on shared storage once moved off local disk).

## Migrations in practice
* Create after model changes: `uv run alembic revision --autogenerate --rev-id 0003 -m "message"`, then review the file by hand (autogenerate does not see CHECK-constraint changes and writes older typing style; run `ruff check --fix`).
* Apply: `uv run alembic upgrade head`. Verify no drift: `uv run alembic check`.
* Never edit an applied revision. Never run `downgrade` on the development database; test downgrades on `marketplace_test`.
