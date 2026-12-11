# Intelligent Document Ingestion Platform

Multi-tenant ingestion platform for RAG: upload documents, then validate, extract, analyze, chunk, embed and index them in Qdrant. Requirements: [`PRD.md`](PRD.md). Plan and progress: [`docs/IMPLEMENTATION_PLAN.md`](docs/IMPLEMENTATION_PLAN.md). Decisions: [`docs/decisions/`](docs/decisions/).

> **Status:** early development (Milestone 4 of 12). Upload, validation and the portal work. **Processing (extraction, chunking, embedding, indexing) is not implemented yet**, so documents stay at *Uploaded*. Not production-ready. Authentication is a **local development implementation** (email + password, JWT); production needs an OIDC provider. See [ADR-0005](docs/decisions/0005-authentication-and-tenancy.md).

## Prerequisites

- Docker with Compose v2 (Docker Desktop, OrbStack or Colima)
- [`uv`](https://docs.astral.sh/uv/) for backend development (installs Python 3.12 automatically)
- Node 20+ (for the portal, from Milestone 4)

## Run the stack

```bash
cp .env.example .env          # then replace the placeholder passwords
docker compose up --build -d  # postgres, redis, qdrant, minio, migrations, api, frontend
curl http://localhost:8000/api/v1/health/ready
```

| URL | What |
|---|---|
| <http://localhost:8080> | Portal |
| <http://localhost:8000/api/v1/docs> | API docs (OpenAPI) |
| <http://localhost:9001> | MinIO console (local object storage) |

### Create demo tenants and users

```bash
# Creates tenants acme and globex, each with admin@<tenant>.example (tenant_admin)
# and user@<tenant>.example (tenant_user). Password: DEMO_USER_PASSWORD from .env.
docker compose run --rm -e DEMO_USER_PASSWORD api python -m app.cli seed-demo

# Log in and call an authenticated endpoint
TOKEN=$(curl -s -X POST http://localhost:8000/api/v1/auth/login \
  -H 'Content-Type: application/json' \
  -d "{\"email\":\"user@acme.example\",\"password\":\"$DEMO_USER_PASSWORD\"}" | jq -r .access_token)
curl -s http://localhost:8000/api/v1/auth/me -H "Authorization: Bearer $TOKEN"
```

Other admin commands: `python -m app.cli create-tenant <name>` and `python -m app.cli create-user --tenant <name> --email <email> --role tenant_user|tenant_admin|platform_admin` (password from `USER_PASSWORD` or a prompt).

## Backend development

```bash
cd backend
uv sync                                   # create .venv with dev tools
uv run uvicorn app.main:create_app --factory --reload     # needs DATABASE_URL reachable (see .env.example)
uv run alembic upgrade head               # apply migrations
uv run alembic revision --autogenerate -m "describe change"   # new migration (review it!)
```

## Portal development

```bash
cd frontend
npm install
npm run dev          # http://localhost:5173, proxies /api to http://127.0.0.1:8000
npm test             # Vitest + Testing Library
npm run typecheck && npm run lint && npm run build
```

The portal keeps the access token in memory only (ADR-0005), so reloading the page signs you out.

## Supported files and upload rules

PDF, DOCX, PPTX, XLSX, CSV, TXT and Markdown, up to 50 MB each and 10 files per upload (configurable). The **content** decides the type: the extension must match it, and the browser's MIME type is ignored. Rejected with a clear message: mismatched extension and content, legacy Office (.doc/.xls/.ppt), macro-enabled or encrypted documents, ZIP archives and ZIP bombs, images and executables, inconsistent CSVs, empty files. Uploading the same file twice (same user) returns the existing document. Try the files in [`sample_documents/`](sample_documents/).

### Tests and checks

```bash
cd backend
uv run pytest                             # unit tests (in-memory SQLite); integration tests skip without services

# Run the whole suite against Postgres instead of SQLite:
TEST_DATABASE_URL=postgresql+psycopg://ingestion:<password>@localhost:5432/ingestion_test uv run pytest
uv run ruff format --check . && uv run ruff check .
uv run mypy

# Integration tests against the compose Postgres (database name must end in _test):
TEST_DATABASE_URL=postgresql+psycopg://ingestion:<password>@localhost:5432/ingestion_test \
  uv run pytest -m integration
```

## Logs

The API writes JSON lines to stdout with `request_id` (also returned as the `X-Request-ID` header) and, when known, `tenant_id`, `document_id` and `job_id`. Query strings and document content are not logged.

```bash
docker compose logs -f api
docker compose logs api | jq 'select(.request_id=="<id>")'
```

## Reset local data

```bash
docker compose down -v    # removes containers AND volumes (all local DB, queue and vector data)
```
