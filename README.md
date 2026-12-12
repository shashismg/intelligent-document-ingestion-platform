# Intelligent Document Ingestion Platform

Upload documents through a portal and have them validated, extracted, analysed, divided into chunks, embedded and indexed in Qdrant, ready for a RAG application. Several tenants share one installation and never see each other's data.

This is the ingestion side only. It has no chat and no search endpoint.

> **Not production-ready.** Sign-in is a local development implementation ([ADR-0005](docs/decisions/0005-authentication-and-tenancy.md)), and there is no malware scanning. See [Known limitations](#known-limitations), which also lists what has not been tested yet.

Requirements: [PRD.md](PRD.md) · Plan and progress: [docs/IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md) · Decisions: [docs/decisions/](docs/decisions/)

## How it works

```mermaid
flowchart LR
    UI[Portal] -->|JWT| API[API<br/>FastAPI]
    API -->|original file| S3[(Object storage)]
    API -->|document, job| PG[(PostgreSQL)]
    API -->|job ID| R[(Redis)]
    R --> W[Worker<br/>Celery]
    subgraph W2[Pipeline in the worker]
        direction LR
        V[Validate] --> E[Extract] --> A[Analyse] --> C[Chunk] --> M[Embed] --> I[Index]
    end
    W --> W2
    S3 --> V
    I -->|vectors| Q[(Qdrant)]
    I -->|chunks, status| PG
```

A document is `completed` only after Qdrant has confirmed the vectors. Temporary faults are retried automatically with increasing delays; damaged or unsupported files fail at once with a clear message. Processing a document twice gives the same chunk IDs, so nothing is duplicated.

## Quick start

You need Docker with Compose v2 (Docker Desktop, OrbStack or Colima) with at least 6 GB of memory for containers, and about 6 GB of disk space.

```bash
cp .env.example .env
```

Edit `.env` and replace every `change-me` value. `JWT_SECRET_KEY` needs at least 32 characters:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(48))"
```

Start everything. The first build downloads the parsing libraries and models and takes a while.

```bash
docker compose up -d --build --wait
```

Create the demo tenants. The password for all of them is `DEMO_USER_PASSWORD` from `.env`.

```bash
set -a; . ./.env; set +a
docker compose run --rm -e DEMO_USER_PASSWORD api python -m app.cli seed-demo
```

Open <http://localhost:8080>, sign in as `admin@acme.example` and upload a file from [sample_documents/](sample_documents/). The document page shows each stage, the chosen chunking policy with the reason, and the indexed chunks.

| Account | Role | Sees |
|---|---|---|
| `user@acme.example`, `user@globex.example` | `tenant_user` | Own uploads |
| `admin@acme.example`, `admin@globex.example` | `tenant_admin` | All documents of the tenant, overview page |
| `ops@platform.example` | `platform_admin` | Job health of all tenants, without filenames or content |

| Address | What |
|---|---|
| <http://localhost:8080> | Portal |
| <http://localhost:8000/api/v1/docs> | API documentation (OpenAPI) |
| <http://localhost:6333/dashboard> | Qdrant dashboard: confirm the stored vectors |

Other accounts: `python -m app.cli create-tenant <name>` and `create-user --tenant <name> --email <email> --role <role>`. The password comes from `USER_PASSWORD` or a prompt.

## Supported files

| Type | Extraction | Chunking policy |
|---|---|---|
| PDF | Docling: layout, headings, tables | `section` with clear headings, otherwise `recursive_text` |
| Scanned PDF | Tesseract OCR, chosen page by page | `layout_ocr` if at least half of the text is recognised text |
| DOCX, Markdown | Headings, lists, tables | `section` or `recursive_text`, as for PDF |
| PPTX | Slides, speaker notes, tables | `slide` |
| XLSX, CSV | Tables with sheet, row numbers and column names | `table_rows` |
| TXT | Paragraphs | `recursive_text` |

The content decides the type. The extension must match it, and the MIME type sent by the browser is ignored. Rejected at upload: mismatched, empty, encrypted, macro-enabled and legacy Office files, archives, images and programs.

Content that is not indexed is listed on the document page, not dropped silently: images, charts, hidden sheets, formulas without a saved result, empty or failed pages, uncertain OCR.

An administrator can set a policy per format: `CHUNKING_POLICY_OVERRIDES=pdf=section,docx=recursive_text`.

## Configuration

All settings are environment variables. [.env.example](.env.example) lists the common ones with comments, and [backend/app/core/config.py](backend/app/core/config.py) is the complete list. The main ones:

| Variable | Default | Meaning |
|---|---|---|
| `JWT_SECRET_KEY` | required | Signs access tokens |
| `MAX_UPLOAD_BYTES` | 50 MB | Size limit per file |
| `MAX_PDF_PAGES`, `MAX_OCR_PAGES`, `MAX_TABLE_CELLS` | 500, 50, 200000 | Limits per document |
| `OCR_ENABLED`, `OCR_LANGUAGES` | `true`, `eng` | Tesseract codes, comma-separated. Rebuild the worker after a change |
| `CHUNK_TARGET_TOKENS`, `CHUNK_OVERLAP_TOKENS` | 400, 50 | Measured with the embedding model's tokenizer |
| `EMBEDDING_MODEL` | `BAAI/bge-small-en-v1.5` | Runs locally (English). Rebuild the worker after a change |
| `MAX_AUTO_RETRIES`, `MAX_MANUAL_RETRIES` | 3, 5 | Retry limits |
| `WORKER_CONCURRENCY` | 1 | Documents processed at the same time; each process loads its own models |

After a change of the embedding model, new documents go to a new collection. Delete and upload existing documents again to move them.

No document content leaves the installation. The models run locally and the usage reports of the model libraries are switched off.

## API

All endpoints are below `/api/v1` and need `Authorization: Bearer <token>`, except health and login.

| Method and path | Purpose |
|---|---|
| `POST /auth/login`, `GET /auth/me` | Sign in, current user |
| `GET /upload-policy` | Limits and formats |
| `POST /documents` | Upload one or more files. Answers with IDs before processing starts |
| `GET /documents`, `GET /documents/{id}` | List, details with stage history |
| `GET /documents/{id}/chunks` | Indexed chunks (not for platform administrators) |
| `POST /documents/{id}/retry`, `POST /documents/{id}/cancel` | Retry a failed or cancelled document, stop a running one |
| `DELETE /documents/{id}` | Delete the file, chunks, vectors and job |
| `GET /jobs/{id}` | Job status |
| `GET /metrics?days=7` | Ingestion health (administrators) |
| `GET /health`, `GET /health/ready` | Process is up; all dependencies are reachable |

```bash
TOKEN=$(curl -s http://localhost:8000/api/v1/auth/login -H 'Content-Type: application/json' \
  -d "{\"email\":\"user@acme.example\",\"password\":\"$DEMO_USER_PASSWORD\"}" | jq -r .access_token)
curl -s http://localhost:8000/api/v1/documents -H "Authorization: Bearer $TOKEN" \
  -F files=@sample_documents/travel-policy.docx | jq
```

## Development

You need [uv](https://docs.astral.sh/uv/) (it installs Python 3.12) and Node 24. Run the dependencies in containers and the code on the host:

```bash
docker compose up -d postgres redis qdrant
cd backend
cp ../.env .env
uv sync --all-groups
uv run python -m app.fetch_models          # about 750 MB, once
```

Set the paths that the last command prints in `backend/.env`, then start three terminals:

```bash
cd backend && uv run alembic upgrade head && uv run uvicorn app.main:create_app --factory --reload
cd backend && uv run celery -A app.workers.main worker --beat --concurrency 1 --loglevel info
cd frontend && npm install && npm run dev          # http://localhost:5173
```

Database changes: edit the models, run `uv run alembic revision --autogenerate -m "describe change"`, review the file, then `uv run alembic upgrade head`.

### Tests

```bash
cd backend
uv run pytest                                     # no services needed
uv run ruff format --check . && uv run ruff check . && uv run mypy
cd ../frontend
npm test && npm run typecheck && npm run lint && npm run build
```

Tests that need models are skipped until `app.fetch_models` has run. Tests against real services:

```bash
cd backend
# PostgreSQL. The name must end in _test: the tests recreate the schema.
TEST_DATABASE_URL=postgresql+psycopg://ingestion:<password>@localhost:5432/ingestion_test uv run pytest
# Redis as broker. Stop the Compose worker first, so that it does not take the test job.
TEST_BROKER_URL=redis://localhost:6379/1 uv run pytest tests/integration/test_celery_worker.py
# Upload to indexed, every format, against the running stack. It deletes what it uploads.
E2E_BASE_URL=http://localhost:8080 DEMO_USER_PASSWORD=<password> uv run pytest tests/e2e
```

### Where things are

| Path | Content |
|---|---|
| `backend/app/api` | HTTP endpoints |
| `backend/app/services/ingestion` | State machine, runner, stages, retry, deletion |
| `backend/app/services/detection`, `extraction`, `analysis`, `chunking`, `embeddings`, `vector_store`, `storage` | One interface each, with its implementations |
| `backend/app/workers` | Celery tasks |
| `frontend/src` | React portal |

To add a file format: extend `detection/formats.py` and the detector, write an extractor that returns a `NormalizedDocument`, and register it in `extraction/factory.py`.

## Logs and health

API and worker write one JSON object per line with `request_id`, `tenant_id`, `document_id` and `job_id`. Document text, filenames, passwords and query strings are not logged. The portal shows the request ID with every error.

```bash
docker compose logs -f api worker
docker compose logs --no-log-prefix worker | jq -R 'fromjson? | select(.document_id=="<id>")'
curl -s http://localhost:8000/api/v1/health/ready | jq
docker compose ps                                  # includes the worker's health check
```

## Troubleshooting

| Symptom | What to do |
|---|---|
| API does not start: `JWT_SECRET_KEY` | Set a value of at least 32 characters in `.env` |
| Documents stay *Queued* | `docker compose ps worker` and `docker compose logs worker`. Lost jobs are queued again within about 15 minutes |
| `OCR_UNAVAILABLE` | OCR is off or the language data is missing. Check `OCR_LANGUAGES`, then rebuild the worker |
| Worker is killed (exit code 137) | Give Docker more memory, or set `WORKER_CONCURRENCY=1` |
| `PROCESSING_TIMEOUT` | Raise `TASK_SOFT_TIME_LIMIT_S` and `TASK_HARD_TIME_LIMIT_S` |
| `EMBEDDING_DIMENSION_MISMATCH` | Another model wrote to this collection. Set a different `QDRANT_COLLECTION_PREFIX` |
| Signed out after a reload | Intended: the token is only kept in memory |

## Reset

```bash
docker compose down -v      # deletes ALL local documents, users, queues and vectors
```

On the host, `backend/.data` holds locally stored files and `backend/models_cache` the models. Both can be deleted.

## Known limitations

**Not tested yet.** The development machine had no container runtime, so these have never run: the Compose stack and its image builds, the migration and row locks on PostgreSQL, Redis as broker, SeaweedFS, and a Qdrant server. The tests used SQLite, a file-based Celery broker, an S3 simulator and the engine embedded in the Qdrant client. Parsing, OCR and embeddings were tested with the real libraries and models. Run the commands under [Tests](#tests) first.

**Before production:**
- Replace the local sign-in with an OIDC provider. There is no login rate limit and no password reset.
- Add malware scanning between upload and processing (`validate` is the place for it).
- Add TLS, backups, secret management and alerts. `GET /metrics` returns JSON, not the Prometheus format.

**Functions:**
- Text in images and charts inside DOCX, PPTX and text PDFs is not read. OCR covers scanned PDF pages.
- The default embedding model is for English.
- A large document must finish within the time limit of its task (300 s by default).
- If a worker is killed while indexing *and* the document is deleted before the job restarts, its vectors stay in Qdrant without a reference.
- Uploads are limited per file and request, not per tenant.
- A classifier for the chunking policy can be plugged in, but none is included.
