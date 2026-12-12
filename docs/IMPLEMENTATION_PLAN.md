# Implementation Plan — Intelligent Document Ingestion Platform (MVP)

Status: **All milestones implemented (2026-12-12). The acceptance runs on the Compose stack (M11, M12) are open until a container runtime is available.** Git: one branch per milestone (`milestone/NN-name`), merged into `main` with `--no-ff`.
Source of truth for requirements: [`PRD.md`](../PRD.md). Engineering rules: [`CLAUDE.md`](../CLAUDE.md).
Decisions: [`docs/decisions/`](decisions/).

## 1. Repository inspection (2026-12-11)

- Repository contains only `PRD.md` and `CLAUDE.md`. Not yet a git repository. No existing code, stack, or conventions to preserve: this is a greenfield scaffold.
- Local machine: Python 3.14 (system), `uv` installed, Node 24 / npm, Apple Silicon (arm64).
- **Not installed locally:** Docker (or any container runtime), PostgreSQL, Redis, Tesseract. See §8 for what this means for verification.

## 2. Architecture overview

```mermaid
flowchart LR
    subgraph Browser
        UI[React + TS portal]
    end
    subgraph API["API process (FastAPI)"]
        AUTH[Auth / tenant context]
        UP[Upload + validation]
        Q[Query endpoints]
    end
    subgraph Worker["Worker process (Celery)"]
        ORCH[Pipeline orchestrator<br/>explicit state machine]
        DET[Format detector]
        EXT[Extractor registry<br/>PDF·OCR·DOCX·PPTX·XLSX·CSV·TXT·MD]
        ANA[Structure analyzer]
        POL[Chunking policy selector]
        CHK[Chunker registry]
        EMB[Embedding provider]
        VS[Vector store adapter]
    end
    PG[(PostgreSQL<br/>tenants · users · documents<br/>jobs · stage events · chunks · audit)]
    OBJ[(Object storage<br/>S3-compatible / local FS)]
    RD[(Redis<br/>broker)]
    QD[(Qdrant)]

    UI -- JWT --> AUTH --> UP
    UI --> Q
    UP -- original file, generated key --> OBJ
    UP -- document + job rows --> PG
    UP -- enqueue job_id --> RD --> ORCH
    Q --> PG
    ORCH --> DET --> EXT --> ANA --> POL --> CHK --> EMB --> VS --> QD
    ORCH -- stage transitions, metrics, chunks --> PG
    EXT -- read original --> OBJ
```

**Request path (API):** authenticate → derive tenant from the user record → stream upload to a temp file with a size cap → sniff signature → checksum → store under generated key → insert `Document` + `IngestionJob` + audit event → enqueue `job_id` → return `202` with IDs. No parsing in the API process beyond signature sniffing.

**Processing path (worker):** load job (tenant-scoped) → `validating` → `extracting` → `analyzing` → `chunking` → `embedding` → `indexing` → `completed`. Each transition is persisted with a timestamp, duration and safe metrics. The document reaches `completed` only after the Qdrant upsert is acknowledged. On failure: `failed` with a stage, an `error_code`, a sanitized message, and a `retryable` flag.

## 3. Repository structure

```text
.
├── backend/
│   ├── app/
│   │   ├── api/            # FastAPI routers, dependencies (auth, tenant ctx), error handlers
│   │   ├── core/           # settings, logging, security (hashing/JWT), errors, ids
│   │   ├── db/             # engine/session, base, alembic env
│   │   ├── models/         # SQLAlchemy ORM models
│   │   ├── schemas/        # Pydantic API + domain schemas (NormalizedDocument, Chunk, …)
│   │   ├── services/
│   │   │   ├── ingestion/  # orchestrator, state machine, repositories, retry policy
│   │   │   ├── detection/  # signature sniffing, OOXML/zip inspection, limits
│   │   │   ├── extraction/ # Extractor protocol, registry, per-format adapters, OCR
│   │   │   ├── analysis/   # structure/quality signals
│   │   │   ├── chunking/   # policy selector, policy registry, chunkers, token counter
│   │   │   ├── embeddings/ # EmbeddingProvider protocol + fastembed adapter
│   │   │   ├── vector_store/ # VectorStore protocol + Qdrant adapter
│   │   │   └── storage/    # ObjectStorage protocol + S3 and local FS adapters
│   │   ├── workers/        # Celery app + task entrypoints (thin)
│   │   ├── cli.py          # seed tenants/users, reset helpers
│   │   └── main.py
│   ├── alembic/            # migrations
│   ├── tests/
│   │   ├── unit/
│   │   ├── integration/    # need Postgres/Redis/Qdrant (docker compose) — marked
│   │   ├── e2e/
│   │   └── fixtures/       # generated synthetic documents
│   ├── pyproject.toml / uv.lock
│   └── Dockerfile          # API + worker image (worker installs tesseract-ocr)
├── frontend/               # React + TypeScript (Vite)
├── docs/
│   ├── IMPLEMENTATION_PLAN.md
│   └── decisions/
├── sample_documents/       # small synthetic docs + generator script
├── .env.example
├── docker-compose.yml
└── README.md
```

## 4. Technology choices (summary — details in ADRs)

| Concern | Choice | Why |
|---|---|---|
| Runtime | Python **3.12** (pinned via `uv`), FastAPI, Pydantic v2 | 3.12 has the widest wheel coverage for parsing/ONNX libs; system 3.14 is too new to rely on |
| Persistence | PostgreSQL 16, SQLAlchemy 2.0, Alembic, psycopg 3 | PRD default; migrations from day one |
| Queue | Celery + Redis, behind a thin `JobQueue` interface | PRD default; `acks_late` so jobs survive worker restarts |
| Object storage | `ObjectStorage` interface; S3 adapter (boto3) against SeaweedFS in compose (ADR-0007); local-FS adapter for dev/tests | PRD default; private bucket |
| Format detection | Own signature sniffer (magic bytes + OOXML `[Content_Types].xml` inspection + UTF-8/CSV heuristics) | No `libmagic` system dependency; OOXML types all look like ZIP to libmagic anyway |
| PDF / DOCX / PPTX | **Docling** (layout, reading order, headings, TableFormer tables, provenance) | Owner decision; PRD-preferred parser — ADR-0003 |
| OCR | Tesseract through Docling (`tesserocr`, whole-region reading, ADR-0003); pypdfium2 text-density pre-check picks text vs full-page OCR mode | Explicit `OCR_ENABLED` / `OCR_LANGUAGES`; `OCR_UNAVAILABLE` instead of silently indexing empty text |
| XLSX / CSV / TXT / MD | openpyxl (read-only, `data_only`), stdlib `csv`, stdlib text + a small Markdown heading parser | Explicit row-range control for row-aware chunking; no models needed |
| Image split | API image without Docling/Torch; worker image with CPU-only Torch and Docling models pre-downloaded at build | Keeps the API small and fast to start; no runtime model downloads |
| Embeddings | `fastembed` (ONNX) with `BAAI/bge-small-en-v1.5` (384-d) as local default; provider interface for external APIs later | No torch, no paid credentials, runs on CPU |
| Token counting | Embedding model's own tokenizer (`tokenizers`) | Chunk sizes are measured in the units that matter for the embedding model's 512-token limit |
| Vector store | Qdrant, single collection, `tenant_id` payload index (`is_tenant`), mandatory tenant filter in the adapter | PRD default; deterministic UUIDv5 point IDs |
| Auth (local) | Email + password (argon2) → short-lived JWT; users seeded by CLI; tenant resolved from DB user, never from the request | Real enough to test isolation; **not** production SSO — ADR-0005 |
| Frontend | React + TypeScript + Vite, no UI framework; XHR for real byte-level upload progress | PRD/CLAUDE.md default; small surface |
| LLM classifier | Interface + feature flag only, **off** in MVP | Deterministic rules first; nothing sent to external LLMs by default |

## 5. Key domain design

### 5.1 State machine
`uploaded → queued → validating → extracting → analyzing → chunking → embedding → indexing → completed`
Any non-terminal → `failed`; `uploaded|queued|failed` → `cancelled`; `failed` → `queued` (retry, only if `retryable` and under the retry cap).
Transitions go through one `transition(job, to_state)` function that rejects anything not in the table and writes a `job_stage_events` row. Document status mirrors the job status.

### 5.2 Normalized document (extractor contract)
`NormalizedDocument { format, extractor_name, extractor_version, metadata, elements[], warnings[], stats }`
`Element { index, type: heading|paragraph|list_item|table|table_row_group|slide|slide_notes|sheet_region|ocr_text|code, text, level?, source: {page?, slide?, sheet?, row_start?, row_end?, heading_path[], bbox?}, table?: {columns[], rows[][]}, confidence? }`
Every adapter must return this. Unsupported elements (images without OCR, charts, embedded objects) produce **warnings**, not silent drops.

### 5.3 Analysis → policy selection (deterministic, recorded)
Signals: format, page/slide/sheet count, text chars per page, ratio of image-only pages, heading count and depth, table count / table-cell ratio, OCR used, average OCR confidence.
Rules (first match wins; versioned `POLICY_VERSION`):
1. spreadsheet/CSV → `table_rows`
2. PPTX → `slide`
3. OCR-derived content above threshold → `layout_ocr`
4. headings ≥ N and heading structure non-trivial → `section`
5. otherwise → `recursive_text` (safe default)

The selected policy, matched rule and signal values are stored on the document (`chunking_decision` JSON). Admin override via config (per format) is supported; per-upload override is not in MVP.

### 5.4 Chunks and IDs
- `chunk_id = uuid5(NS, f"{tenant_id}:{document_id}:{policy_id}@{policy_version}:{chunk_index}")` — also the Qdrant point ID.
- Chunk rows (Postgres) hold text, token count, source location, strategy, policy version, content hash. Postgres is the source of truth; Qdrant payload holds the text plus filter metadata for downstream retrieval (ADR-0006).
- Re-processing: upsert the new point set, then delete this document's points whose IDs are not in the new set. Chunk rows are replaced in one transaction. Retries therefore never multiply chunks or vectors.
- Table chunkers never split a row; each chunk repeats the header row so rows keep their column context.

### 5.5 Errors and retries
- `PermanentError` (unsupported, corrupt, encrypted, macro-enabled, limits exceeded, OCR unavailable) → `failed`, `retryable=false`.
- `TransientError` (storage/Qdrant/embedding timeouts, connection errors) → automatic Celery retry with exponential backoff (max 3); after exhaustion → `failed`, `retryable=true`, so the user can retry manually.
- User-facing messages come from an error-code catalogue. Raw exception text and stack traces go only to the server log, never to document text.

### 5.6 Security controls
Tenant scoping in every repository method (`tenant_id` is a required argument; no unscoped queries); tenant filter enforced inside the Qdrant adapter; generated storage keys (`tenants/{tenant_id}/documents/{document_id}/original`); display-name sanitisation; size cap enforced while streaming; ZIP-bomb guard (entry count, total uncompressed size, compression ratio) before opening OOXML; reject macro-enabled OOXML (`vbaProject.bin` / macro content types) and encrypted PDFs/OOXML; per-format page/row/cell limits; Celery soft/hard time limits; malware scanning as a documented `MalwareScanner` hook (no-op locally).

## 6. Milestones

Each milestone ends with: tests + `ruff` + `mypy` (backend) / `tsc` + lint (frontend), a summary (files, behaviour, commands, results, gaps), and an update to this file. A milestone is not marked done if its acceptance criteria fail.

| # | Milestone | Deliverables | Acceptance |
|---|---|---|---|
| 1 | Plan & architecture | This plan, ADRs | Reviewed/approved |
| 2 | Backend skeleton | `uv` project (py3.12), settings, structured logging + request IDs, SQLAlchemy models (tenant, user, document, job, stage event, chunk, audit), Alembic initial migration, `/api/v1/health`, docker-compose (postgres, redis, qdrant, object storage), `.env.example`, Dockerfile | App boots; migration applies; health test; lint/type clean |
| 3 | Auth & tenant foundation | Password hashing, JWT login, `current_principal` dependency, roles, seed CLI, tenant-scoped repository base | Tests: unauthenticated → 401; tenant derived from token; forged tenant header ignored |
| 4 | Storage + secure upload API + minimal portal | `ObjectStorage` (local + S3), streaming upload with size cap, signature detection, checksum, safe keys, tenant-scoped dedupe, document/job creation, list/detail endpoints; React portal v0: login, drag/drop + picker upload with byte progress, document list | Tests: spoofed extension/MIME, zero-byte, oversized, traversal filenames, unsupported formats, cross-tenant list/detail |
| 5 | Job queue & lifecycle | Celery app, enqueue, state machine, stage events, job status endpoint, retry & cancel endpoints, audit events | Tests: every valid/invalid transition, retry eligibility, retry cap, cross-tenant retry denied |
| 6 | Detection & extraction adapters | Extractor protocol + registry, Docling adapters (PDF text, PDF OCR, DOCX, PPTX), openpyxl XLSX, CSV, TXT, MD; zip/macro/encryption guards; synthetic fixture generator | Fixture test per format incl. scanned PDF (OCR test skipped with a reason when Tesseract is absent) |
| 7 | Normalized model validation | Schema validation of adapter output, warnings, stats, source references | Normalized-result tests for each adapter |
| 8 | Analysis & chunking | Analyzer, policy registry/selector with recorded reasons, 5 chunkers, token counter, stable IDs | Tests: selection per signal set, boundaries, no split rows, overlap, metadata, ID stability |
| 9 | Embeddings & Qdrant | Provider protocol + fastembed adapter, batching, dimension validation, Qdrant adapter (collection bootstrap, upsert, stale delete, delete-by-document, tenant-filtered search helper) | Tests: provider errors, dimension mismatch, upsert idempotency, deletion, tenant filter (Qdrant in-memory for unit; real Qdrant for integration) |
| 10 | Retry, idempotency, deletion, isolation | Full orchestrator wiring, transient vs permanent handling, delete document (rows, object, vectors), isolation suite | Tests: re-run job → same point count; Tenant A cannot list/inspect/retry/delete/search B |
| 11 | Portal completion + observability + E2E | Portal: stage status, detail with extraction/chunking summary, retry, delete, sanitized errors; stage metrics; worker health; E2E test upload → completed | E2E green against compose stack |
| 12 | Docs & local validation | README (setup, env vars, run, tests, migrations, logs, reset, troubleshooting, supported formats, limitations), sample documents, Mermaid diagram | Fresh clone → upload sample → `completed` by following README |

Per owner decision, a minimal portal ships in M4 and grows with each milestone.

## 7. Assumptions and conservative defaults

| Open decision (PRD §18) | Default |
|---|---|
| React vs Streamlit | React + TypeScript (Vite) |
| Embedding model | Local `fastembed` `BAAI/bge-small-en-v1.5`; external providers via adapter later, only when explicitly configured |
| Limits | 50 MB per file, 10 files per request, 500 PDF pages, 50 OCR pages, 200k spreadsheet cells, 300 s soft / 360 s hard task limit; all configurable |
| Chunk text storage | Postgres (source of truth) + Qdrant payload |
| Auth provider | Local email/password + JWT (dev only); OIDC is the production integration point |
| OCR | Tesseract, `eng` by default, configurable languages |
| Retention/deletion | Hard delete on user request (rows, original file, vectors); no automatic retention job in MVP |
| LLM classification | Off; interface + flag only |
| Duplicate uploads | Same tenant + same uploader + same checksum + not deleted → return the existing document (`duplicate: true`). Never deduplicate across tenants or users |
| Document visibility | `tenant_user` sees own uploads; `tenant_admin` sees all of the tenant's documents; `platform_admin` sees job health/metadata but **not** document text |
| Legacy formats (.doc/.ppt/.xls), macro-enabled OOXML, encrypted files | Rejected with a clear error |

## 8. Environment constraint: no container runtime on this machine

Verified locally with real libraries and models: all extractors including OCR, chunking, embeddings, the Qdrant adapter on the engine embedded in `qdrant-client`, the S3 adapter over HTTP against a simulator, a real Celery worker process over a file-based broker, and the full flow over HTTP on SQLite.

**Not verified**, in the order to check once Docker is available:
1. `docker compose up -d --build --wait` (image builds, SeaweedFS, migration, health checks)
2. `TEST_DATABASE_URL=… uv run pytest` (migration, constraints and row locks on PostgreSQL)
3. `TEST_BROKER_URL=redis://… uv run pytest tests/integration/test_celery_worker.py`
4. `E2E_BASE_URL=http://localhost:8080 … uv run pytest tests/e2e` (everything together, with a Qdrant server)

## 9. Progress log

| Milestone | Status | Notes |
|---|---|---|
| 1 | Done (approved 2026-12-11) | Plan + ADR-0001…0006. Owner decisions: install container runtime; Docling primary (ADR-0003 revised); minimal UI at M4 |
| 2 | Done, partially verified | FastAPI app factory, settings (secrets as `SecretStr`), JSON logging with correlation context, request-ID middleware, sanitized error envelope, liveness + readiness (DB), 7 ORM models, Alembic migration `0001`, Dockerfile, compose (postgres, redis, qdrant, migrate, api), `.env.example`. 21 unit tests pass; ruff + mypy --strict clean. **Not yet verified:** migration applied to real Postgres + drift check (`tests/integration/test_migrations_pg.py`, skipped: no Docker); `docker compose up` build. MinIO moved to M4 and the worker service to M5, when they are first used. |
| 3 | Done | argon2id hashing, JWT access tokens (`sub` only; fixed algorithm list; iss/aud/exp/typ required), `POST /auth/login`, `GET /auth/me`, async `get_current_principal` that reloads user and tenant on **every** request (disabled users/suspended tenants rejected at once) and binds `tenant_id`/`user_id` to the log context, `require_roles`, `scope_to_tenant` query helper, admin CLI (`create-tenant`, `create-user`, `seed-demo`; passwords never on the command line). Equal-timing login failures with one generic message; no email or password in logs. 63 tests pass (SQLite in-memory; the same suite runs on Postgres with `TEST_DATABASE_URL`); ruff + mypy clean. **Gaps:** no login rate limiting or lockout (production: put it at the gateway/IdP); no refresh tokens; Postgres run still pending a container runtime. |
| 4 | Done | **Backend:** `ObjectStorage` protocol with local-FS (atomic writes, 0600 files, key validation) and S3/MinIO adapters; content-based detector (ADR-0002) covering PDF, OOXML via `[Content_Types].xml`, OLE2, other binary signatures, UTF-8/UTF-16/cp1252 text, CSV column consistency; ZIP-bomb guards; rejection of macro-enabled, encrypted, legacy-Office and mismatched files with user-safe codes. Upload service streams to a temp file with a hard size cap while hashing, deduplicates per (tenant, uploader, SHA-256) (race-safe through the unique constraint), stores under a generated key, writes document + job + stage event + audit event in one transaction, and deletes the object again if the DB write fails. Whole-request body cap middleware (413). `POST /documents` (per-file outcome: accepted/duplicate/rejected/failed, HTTP 202), `GET /documents` (pagination, status filter), `GET /documents/{id}` (job + stage history), `GET /upload-policy`. Visibility: users see their own uploads, admins see the whole tenant, other tenants get 404. App started with `uvicorn --factory` (no import-time side effects). `init-storage` CLI. **Portal (React 19 + TS + Vite):** sign-in, drag-and-drop + picker, multi-file, client pre-checks, real byte progress via XHR, per-file outcomes, document list with auto-refresh while processing, detail page with stage tracker (no fake percentages), sanitized errors with request reference, sign-out on 401/expiry, keyboard focus styles, dark mode, responsive. **Compose:** MinIO (*correction: that image tag does not exist; replaced by SeaweedFS in M5, ADR-0007*), nginx-served portal with security headers. Sample documents. **Tests:** backend 147 passed (2 integration skipped: Postgres, MinIO); frontend 13 passed; ruff, mypy --strict, tsc, oxlint, production build clean. Manually verified end to end through the Vite proxy against a SQLite-backed instance. **Not verified:** Compose build/run (no Docker), S3 adapter against MinIO. |
| 5 | Done | One transition table and one `transition()` function; stage events with durations and safe metrics; `JobQueue` interface with a Celery adapter (publishes by task name, job ID only); `PipelineRunner` with row-locked claim, attempt fencing (a cancelled, deleted or superseded run cannot write), automatic retries with exponential backoff, lost-worker recovery bounded by the same budget, soft time limit, and no library messages in logs. Stale-job recovery on a beat schedule. `GET /jobs/{id}`, `POST /documents/{id}/retry`, `POST /documents/{id}/cancel`. A pipeline without an indexing stage can never report `completed`. Compose: worker service; MinIO replaced by SeaweedFS. Fixed: S3 adapter leaked raw boto errors when storage was unreachable. Tests: 173 passed, including a real Celery worker process (filesystem broker) and the S3 adapter over HTTP (moto). **Not verified:** Redis as broker, SeaweedFS, Postgres row locks (SQLite ignores `FOR UPDATE`). |
| 6 + 7 | Done | Normalized contract (`NormalizedDocument`, validated ordering, table shape and locations) and extractors for all seven formats: Docling for PDF, DOCX and PPTX; openpyxl for XLSX (tables split at blank rows, title lines, hidden sheets and formulas without saved results reported); standard library for CSV, TXT, Markdown. Page-level scan detection selects no, partial or full OCR. Limits for pages, OCR pages, cells and characters. Skipped images, charts, embedded files, failed or empty pages, and uncertain OCR are recorded as warnings. Missing OCR is the explicit error `OCR_UNAVAILABLE`. `app.fetch_models`, worker image with models baked in, CPU-only PyTorch on Linux. Fixed during testing: OCR lost lines through Docling's adapter (ADR-0003 revision); openpyxl relied on the filename extension. Tests: 208 passed, 1 skipped (Postgres), with real Docling models and real OCR. **Not verified:** worker image build. |
| 8 | Done | `DocumentSignals` (numbers only, no text), `PolicySelector` (administrator override per format → fixed rules → optional classifier for prose only, schema-validated, off by default, no implementation shipped) with the deciding rule, reason, signals and version recorded. Five chunkers on one packing core: overlap repeats whole sentences, headings stay with their text, short sibling sections are merged, tables keep whole rows with column names. Sizes are counted with the embedding model's tokenizer **without truncation**. A single row larger than a chunk is divided (same row number on all parts), because the model would otherwise ignore its end. Stable UUIDv5 chunk IDs (pinned by a test). 48 chunking tests. |
| 9 | Done | `EmbeddingProvider` with a local `fastembed` adapter (batched, lazy, offline once the models are prepared) and checks on count, dimension and finite values. `VectorStore` with a Qdrant adapter: one collection per model and dimension, tenant payload index, confirmed writes, removal of stale points and of vectors from an earlier model, tenant filter inside the adapter. Typed transient and permanent errors. `embedding` and `indexing` stages complete the pipeline; chunk rows are replaced in the transaction that sets `completed`. API readiness includes the vector store. Tests: 278 passed, 1 skipped, with the real embedding model and the engine embedded in `qdrant-client`. **Not verified:** a real Qdrant server. |
| 10 | Done | `DELETE /documents/{id}` removes vectors, file, then rows (audited; `DELETE_INCOMPLETE` and repeatable if a dependency fails); `GET /documents/{id}/chunks` (not for platform administrators). Suite through the API and the real pipeline: all 8 sample documents reach `completed`; a crash after the vector write never shows `completed` and a retry gives the same points and rows; store outages are retried automatically; delete or cancel during indexing leaves no vectors; other tenants, other users and platform administrators get 404 (or 403 for chunks) on every document and job endpoint, with forged tenant headers; the same file in two tenants stays separate in search and deletion. 297 passed, 1 skipped. **Known gap:** if a worker process is killed during indexing *and* the document is deleted before the job is redelivered, its vectors stay in Qdrant unreferenced. |
| 11 | Done except the Compose run | **Portal:** retry, cancel and delete (with confirmation) where the server allows them, processing summary with the reason for the chunking policy and extraction notes, chunk viewer (plain text only), paging, overview page for administrators; the stage tracker shows only the current attempt. **Backend:** `GET /metrics` (status counts, failure rate, retries, stage latency percentiles per format, recent failures; own tenant for tenant administrators, all tenants without filenames plus queue depth and workers for platform administrators). Fixed: Markdown horizontal rules were indexed as text. **E2E:** `tests/e2e` runs over HTTP against any instance; it passed for all 8 sample formats on a local instance with real Docling, OCR and embedding models, but with SQLite, an in-process worker and embedded Qdrant. **Acceptance "green against the Compose stack" is open: no container runtime.** |
| 12 | Documentation done, **validation open** | README rewritten (quick start, formats, configuration, API, development, tests, logs, troubleshooting, reset, limitations). Compose passes every documented setting. Usage reporting of ONNX Runtime and Hugging Face libraries switched off. Checked without containers: models load offline from a read-only directory; the lock file has Linux wheels for x86-64 and arm64; a forked Celery worker runs Docling, OCR, chunking and embedding; 304 backend and 20 portal tests pass. **Open:** "fresh clone → upload → completed by following the README" needs `docker compose`. |
| After MVP | Done | Processing summary explains the choices: a Step / Choice / Why table for extractor, chunking strategy and embedding model. The reasons are built from facts of the file and stored when the step runs (`extractor_reason`, `embedding_reason`, migration `0002`; chunking in `chunking_decision`). The embedding model stays one setting for the whole installation, and the text says so. |
