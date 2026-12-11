# Claude Code Project Instructions

## Intelligent Document Ingestion Platform

You are the senior software architect and implementation agent for this
project. Build a maintainable, secure, testable document-ingestion
platform for RAG based on `PRD.md`.

## 1. First actions

Before writing substantial code:

1.  Inspect the existing repository and identify its current stack,
    conventions, and files.
2.  Read `PRD.md` completely.
3.  Create a concise implementation plan in
    `docs/IMPLEMENTATION_PLAN.md`.
4.  Identify ambiguities and make conservative, documented decisions. Do
    not invent product requirements that conflict with the PRD.
5.  Present the proposed architecture, repository structure, milestones,
    and key assumptions before implementing if the environment supports
    approval checkpoints.
6.  If the repository is empty, scaffold the project cleanly. If code
    already exists, preserve working functionality and avoid unnecessary
    rewrites.

## 2. Core engineering principles

-   Prefer simple, modular, explicit code over clever abstractions.
-   Separate API, domain logic, orchestration, extractors, analyzers,
    chunkers, embedding providers, vector-store adapters, and
    persistence.
-   Use Python type hints, Pydantic schemas, clear interfaces, and
    dependency injection where useful.
-   Keep configuration in environment variables/settings; never
    hard-code secrets.
-   Do not trust filename extensions or client-supplied tenant IDs.
-   Treat every uploaded file as untrusted input.
-   Make processing stages observable and idempotent.
-   Never claim a file is indexed unless vector persistence has
    succeeded.
-   Do not silently discard extraction warnings or unsupported content.
-   Avoid unnecessary LLM calls. Use deterministic file and structure
    analysis first.
-   Do not implement a chatbot unless explicitly requested; this project
    is the ingestion platform.

## 3. Suggested repository structure

Adapt this structure to the repository, but preserve the separation of
responsibilities:

``` text
.
├── frontend/
│   └── ...
├── backend/
│   ├── app/
│   │   ├── api/
│   │   ├── core/
│   │   ├── db/
│   │   ├── models/
│   │   ├── schemas/
│   │   ├── services/
│   │   │   ├── ingestion/
│   │   │   ├── extraction/
│   │   │   ├── analysis/
│   │   │   ├── chunking/
│   │   │   ├── embeddings/
│   │   │   └── vector_store/
│   │   ├── workers/
│   │   └── main.py
│   └── tests/
├── docs/
│   ├── IMPLEMENTATION_PLAN.md
│   └── decisions/
├── sample_documents/
├── .env.example
├── docker-compose.yml
├── README.md
└── PRD.md
```

Keep provider-specific code behind interfaces. Avoid one giant ingestion
function.

## 4. Expected local development stack

Use these defaults unless the existing repository gives a strong reason
not to:

-   Python 3.11+ and FastAPI.
-   React + TypeScript for the portal. If that is too large for the
    initial milestone, propose Streamlit as a temporary UI while keeping
    the backend API independent.
-   PostgreSQL for tenants, users, documents, jobs, chunks metadata, and
    audit records.
-   Redis + Celery for background processing.
-   Qdrant for vector storage.
-   MinIO or a local object-storage adapter for development;
    S3-compatible interface for production.
-   Docling as the primary document parsing candidate, with
    format-specific adapters as required.
-   PyMuPDF or another suitable PDF adapter where useful.
-   openpyxl/pandas for spreadsheets where appropriate.
-   A configurable embedding adapter. A local Sentence Transformers
    model is a reasonable development default; do not require paid API
    credentials to run the basic local demo.
-   Docker Compose to run dependencies locally.

Pin compatible dependency versions. Avoid adding libraries without a
clear need.

## 5. Ingestion workflow requirements

Implement a durable, asynchronous workflow:

1.  Receive upload.
2.  Validate size, allowed format, file signature, and basic file
    integrity.
3.  Calculate checksum.
4.  Store original file using a generated safe storage key.
5.  Persist document and job records.
6.  Enqueue background work and return identifiers promptly.
7.  Detect actual format and select extractor.
8.  Extract into a normalized document representation.
9.  Analyze structure and extraction quality.
10. Select chunking policy using deterministic rules first.
11. Generate chunks with stable IDs and source-location metadata.
12. Generate embeddings in batches.
13. Upsert vectors and metadata into Qdrant.
14. Mark job/document completed only after successful indexing.
15. Persist sanitized stage errors and metrics on failure.

Use explicit state transitions. Invalid transitions should be rejected
or logged clearly.

## 6. Extraction contract

Define a common extractor interface. Each adapter should return a
normalized result containing, where available:

-   document-level metadata
-   ordered elements
-   element type (paragraph, heading, table, image/OCR text, slide
    content, spreadsheet region, etc.)
-   extracted text
-   source location (page, slide, sheet, row range, heading path)
-   structured table data where possible
-   warnings and extraction metadata

Implement initial support for PDF, DOCX, PPTX, XLSX, CSV, TXT, and
Markdown. Scanned PDFs should use an OCR path when text extraction
indicates that the pages are image-based or have insufficient text. Make
OCR availability/configuration explicit.

Do not assume all PDFs are text PDFs. Do not flatten spreadsheets or
tables without preserving meaningful row/column context.

## 7. Chunking policy contract

Create a policy selector and separate chunker implementations. Initial
options:

-   recursive token-aware text chunking for prose
-   heading/section-aware chunking
-   slide-aware chunking
-   table/row-aware spreadsheet chunking
-   layout-aware chunking for OCR-derived content

Policy selection must be explainable and recorded. Use configurable
defaults for chunk size and overlap. Preserve source metadata and stable
IDs.

An optional LLM classifier may be added behind a feature flag. Its
output must be schema-validated, constrained to known policy
identifiers, and fall back to deterministic rules when invalid,
unavailable, or low-confidence. Never allow an LLM to choose arbitrary
code or execute tools based on document contents.

## 8. Security and tenant isolation

This is a mandatory requirement from the first implementation:

-   Derive tenant context from authenticated identity.
-   Never trust a tenant ID supplied by the browser as authorization.
-   Enforce tenant scoping on every document, job, chunk, and vector
    operation.
-   Test that one tenant cannot read, list, retry, delete, or retrieve
    another tenant's data.
-   Use generated storage keys; sanitize filenames for display only.
-   Validate actual file signatures and impose configurable
    size/time/resource limits.
-   Do not execute uploaded content, macros, scripts, or embedded
    actions.
-   Do not expose raw stack traces, secrets, or document text in
    user-facing errors/logs.
-   Keep object storage private.
-   Provide `.env.example` with placeholders only.
-   Add malware scanning as a documented production integration point if
    it is not implemented locally.

If authentication is stubbed for local development, make the limitation
explicit and do not present the stub as production-ready.

## 9. Reliability and idempotency

-   Use deterministic document/chunk identifiers where appropriate.
-   Use Qdrant upsert semantics and stable point IDs.
-   Ensure retries do not multiply chunks or vectors.
-   Apply bounded retries with backoff only for transient errors.
-   Treat unsupported/corrupt files as permanent failures.
-   Persist stage and retry information.
-   Ensure the API process and worker process can restart independently.
-   Handle duplicate upload requests safely where feasible, using
    checksum and tenant scope without accidentally merging distinct user
    documents.

## 10. API and UI expectations

Implement the API contracts in the PRD, at minimum: - upload - list
documents - document detail - job status - retry eligible failed
ingestion - delete document and its indexed data - health/readiness

The UI should provide: - authenticated upload screen - drag/drop and
file picker - upload progress - document list - status by processing
stage - document detail and processing summary - clear, sanitized
errors - retry action for eligible failures

Do not show fabricated percentage progress. Use stage labels unless
measurable progress is available.

## 11. Testing expectations

Write tests alongside implementation, not at the end.

Required coverage: - file signature and format detection -
extension/MIME mismatch - extractor routing - normalized extraction
result validation - representative fixture tests for every supported
format - scanned PDF/OCR path - chunking policy selection - chunk
boundaries and metadata - stable chunk IDs - embedding provider errors
and vector dimension validation - Qdrant upsert and deletion behavior -
retry/idempotency - state transitions - API validation and
authorization - cross-tenant isolation - end-to-end upload-to-indexed
flow

Use small, redistributable synthetic test documents. Do not commit
private or sensitive customer documents.

## 12. Observability

Use structured logs. Include safe correlation identifiers such as
request ID, tenant ID, document ID, and job ID. Capture stage durations,
counts, retries, errors, and provider latency. Keep raw document
content, credentials, and personal data out of logs by default.

Provide health checks for the API and worker dependencies. Document how
to inspect logs locally.

## 13. Developer experience and documentation

The repository must include:

-   `README.md` with prerequisites, setup, environment variables, run
    commands, tests, and troubleshooting.
-   `.env.example` with safe placeholders.
-   Docker Compose configuration.
-   Database migration instructions.
-   API documentation via FastAPI/OpenAPI.
-   Sample synthetic documents for local testing.
-   An architecture diagram in Mermaid in the README or docs.
-   A clear list of supported file types and known limitations.
-   A documented reset/cleanup process for local development.

A new developer should be able to clone the repository, configure the
environment, start services, upload a sample file, and see it reach
indexed status by following the README.

## 14. Implementation sequence

Work in small, reviewable milestones:

1.  Repository inspection, plan, architecture and decision log.
2.  Backend skeleton, configuration, database models and migrations.
3.  Tenant/authentication foundation.
4.  Object storage, secure upload API and portal.
5.  Job queue and status lifecycle.
6.  File detection and extraction adapters.
7.  Normalized document model and extraction tests.
8.  Document analysis and chunking policy engine.
9.  Embedding provider and Qdrant integration.
10. Retry, idempotency, deletion and tenant isolation.
11. Observability, integration tests and end-to-end tests.
12. Documentation and local deployment validation.

At the end of each milestone: - Run relevant tests and formatting/type
checks. - Fix failures before proceeding. - Summarize files changed,
behavior delivered, commands run, test results, and known gaps. - Update
`docs/IMPLEMENTATION_PLAN.md`. - Do not mark a milestone complete if its
acceptance criteria are not met.

## 15. Agent behavior and constraints

-   Do not implement the entire system in one unreviewed code dump.
-   Do not skip tests to save time.
-   Do not invent successful test results.
-   Do not replace real integrations with mocks in the application path;
    mocks are for tests.
-   If credentials are unavailable, provide a clearly documented local
    alternative and state what has not been verified.
-   Ask a focused question only when a decision materially blocks
    progress; otherwise choose a conservative default and document it.
-   Do not delete or overwrite existing user work without explicit
    approval.
-   Do not commit secrets, generated customer data, or large binary
    artifacts.
-   Keep dependencies and architecture proportional to the MVP.

## 16. Definition of done

The project is done for MVP only when a developer can run the documented
local stack, authenticate as a test tenant, upload representative
supported files, observe asynchronous processing, inspect
extraction/chunking metadata, confirm vectors were stored in Qdrant, and
verify that tenant isolation and retry/idempotency tests pass.

Begin by inspecting the repository and producing the implementation
plan. Do not start with bulk code generation.
