# Intelligent Document Ingestion Platform

Multi-tenant ingestion platform for RAG: upload documents, then validate, extract, analyze, chunk, embed and index them in Qdrant. Requirements: [`PRD.md`](PRD.md). Plan and progress: [`docs/IMPLEMENTATION_PLAN.md`](docs/IMPLEMENTATION_PLAN.md). Decisions: [`docs/decisions/`](docs/decisions/).

> **Status:** early development (Milestone 2 of 12). Not production-ready. Authentication is not implemented yet.

## Prerequisites

- Docker with Compose v2 (Docker Desktop, OrbStack or Colima)
- [`uv`](https://docs.astral.sh/uv/) for backend development (installs Python 3.12 automatically)
- Node 20+ (for the portal, from Milestone 4)

## Run the stack

```bash
cp .env.example .env          # then replace the placeholder passwords
docker compose up --build -d  # postgres, redis, qdrant, migrations, api
curl http://localhost:8000/api/v1/health/ready
```

API docs (OpenAPI): <http://localhost:8000/api/v1/docs>

## Backend development

```bash
cd backend
uv sync                                   # create .venv with dev tools
uv run uvicorn app.main:app --reload      # needs DATABASE_URL reachable (see .env.example)
uv run alembic upgrade head               # apply migrations
uv run alembic revision --autogenerate -m "describe change"   # new migration (review it!)
```

### Tests and checks

```bash
cd backend
uv run pytest                             # unit tests; integration tests skip without services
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
