# Product Requirements Document (PRD)

## Intelligent, Multi-Format Document Ingestion Platform for RAG

**Document status:** Draft v1.0\
**Product type:** Web application + ingestion API + background
processing workers\
**Primary users:** Client users, tenant administrators, platform
administrators\
**Primary outcome:** Allow an authenticated client to upload supported
documents and have the platform validate, extract, analyze, chunk,
embed, and index them with minimal manual configuration.

------------------------------------------------------------------------

## 1. Product summary

Build a multi-tenant document ingestion portal that accepts supported
document formats and automatically routes each file through an
appropriate processing pipeline. The platform should inspect file type
and document structure, select suitable extraction and chunking
strategies, generate embeddings, and store chunks with traceable
metadata in a vector database.

The product must not assume that one extraction or chunking method works
for every file. It should use deterministic format detection and
configurable rules first, document-structure analysis where appropriate,
and optional LLM-assisted classification only when needed.
Low-confidence or unsupported cases must be surfaced clearly rather than
silently producing poor data.

This is an ingestion platform foundation for downstream RAG
applications. A chat interface is not part of the initial MVP.

## 2. Problem statement

In a conventional RAG prototype, developers often write a pipeline for a
known document set: choose a loader, extraction method, chunk size,
overlap, embedding model, and vector store during development.

That approach does not scale well when external clients upload unknown
files through a portal. The platform needs reusable routing and
processing capabilities so that users do not need a developer to write a
new ingestion script for every uploaded document.

## 3. Goals

1.  Provide a simple authenticated portal for uploading documents.
2.  Support a defined set of common file formats.
3.  Validate uploads safely before processing.
4.  Detect actual file type using content/signature checks, not
    extension alone.
5.  Route each supported format to a suitable extractor.
6.  Detect useful document structure such as headings, paragraphs,
    tables, pages, and slides where available.
7.  Select a chunking policy using configurable rules and document
    structure.
8.  Generate embeddings for each chunk.
9.  Store vectors and searchable metadata in a vector database.
10. Track ingestion status, progress, errors, and processing metrics.
11. Isolate tenant data during ingestion and retrieval.
12. Make processing modular so new file types, extractors, chunkers, and
    embedding providers can be added.

## 4. Non-goals for MVP

-   A full conversational RAG chatbot.
-   Guaranteed perfect extraction from every possible document.
-   Training or fine-tuning foundation models.
-   Supporting every proprietary or encrypted file format.
-   Complex visual document editing.
-   Autonomous LLM decisions without validation or policy constraints.
-   Large-scale distributed deployment or multi-region availability.
-   Automatic deletion policies beyond a basic configurable retention
    approach.

## 5. Users and roles

### 5.1 Tenant user

-   Sign in to the portal.
-   Upload one or more supported files.
-   View their own uploaded documents and ingestion status.
-   Inspect basic processing results and errors.
-   Retry an eligible failed ingestion, subject to permissions.

### 5.2 Tenant administrator

-   Perform tenant-user actions.
-   View tenant-level ingestion history and usage.
-   Manage tenant users if user administration is included in the chosen
    authentication implementation.

### 5.3 Platform administrator

-   View platform-level job health and failures.
-   Inspect processing configuration and supported formats.
-   Manage global processing policies.
-   Must not expose tenant document content unnecessarily.

## 6. MVP scope and supported formats

Implement these formats in the first release:

  -----------------------------------------------------------------------
  Format                  Initial handling        Candidate tools
  ----------------------- ----------------------- -----------------------
  PDF with embedded text  Text and layout         Docling or PyMuPDF
                          extraction              

  Scanned/image PDF       OCR and layout-aware    Docling OCR integration
                          extraction              or Tesseract

  DOCX                    Paragraphs, headings,   Docling or python-docx
                          tables                  

  PPTX                    Slide-aware extraction  Docling or python-pptx

  XLSX                    Sheet/table-aware       openpyxl or pandas
                          extraction              

  CSV                     Row/table-aware         Python csv or pandas
                          extraction              

  TXT / Markdown          Text extraction         Standard Python
                                                  libraries
  -----------------------------------------------------------------------

The system must identify unsupported, encrypted, corrupt, or invalid
files and provide a useful error. Do not silently treat an unsupported
file as plain text.

## 7. User journey

1.  User signs in.
2.  User opens the upload page.
3.  User selects or drags one or more files into the upload area.
4.  The portal validates basic file constraints and submits the upload.
5.  The backend stores the original file in object storage.
6.  The backend creates an ingestion job and returns a job ID.
7.  The portal displays the job as queued/processing.
8.  A background worker validates and processes the file.
9.  The worker detects the format and routes it to the correct
    extractor.
10. The extraction result is normalized into a common internal document
    representation.
11. The system analyzes structure and selects a chunking policy.
12. The chunker creates chunks and preserves source metadata.
13. The embedding provider generates vectors.
14. Vectors and metadata are upserted into the vector database.
15. The job is marked indexed, or failed with a stage-specific error.
16. The user can inspect the status and relevant processing summary.

## 8. Functional requirements

### FR-01: Authentication and tenant context

-   Users must authenticate before uploading or viewing documents.
-   Every user and document must be associated with a tenant ID.
-   Tenant ID must be derived from the authenticated identity/session,
    not trusted from an arbitrary client-supplied request field.
-   Every document, job, chunk, and vector must carry tenant-scoping
    metadata.
-   Authorization must be enforced server-side on every read, update,
    retry, and delete operation.

### FR-02: Upload portal

-   Support drag-and-drop and file-picker upload.
-   Support multiple file selection.
-   Show filename, size, upload progress, and submission result.
-   Enforce configurable maximum file size and batch limits.
-   Show clear messages for unsupported or rejected files.
-   Do not expose direct filesystem paths to users.

### FR-03: Secure file validation

-   Validate extension, MIME type, and file signature/magic bytes.
-   Generate an internal document ID and safe storage key; never use an
    untrusted filename as a storage path.
-   Reject path traversal, malformed files, zero-byte files, and
    disallowed formats.
-   Configure limits for archive expansion, page count, processing time,
    and memory where relevant.
-   Treat uploaded documents as untrusted input. Do not execute macros,
    scripts, embedded actions, or arbitrary content.
-   Add malware scanning as a production deployment integration point.
-   Store original files in private object storage.

### FR-04: File detection and routing

-   Detect the actual file format from file content.
-   Route each supported format to a dedicated extractor adapter.
-   Keep routing logic separate from extractor implementations.
-   Make the registry extensible so a new extractor can be added without
    rewriting the orchestration layer.
-   Record the detected format, extractor name, and extractor version.

### FR-05: Extraction and normalized representation

-   Extract text and available structural elements.
-   Preserve source references such as page number, slide number, sheet
    name, row range, heading path, and table identity where applicable.
-   Normalize output into a common internal representation, for example:
    -   document metadata
    -   ordered elements
    -   element type
    -   extracted text
    -   source location
    -   optional table structure
    -   extraction warnings
-   Preserve reading order as well as the extractor allows.
-   Record warnings for missing text, OCR use, extraction failures, and
    unsupported elements.
-   Avoid flattening tables into ambiguous text when a structured
    representation can be preserved.

### FR-06: Document analysis and classification

-   Determine basic characteristics such as text density, page count,
    presence of tables, headings, scanned pages, and layout complexity.
-   Use deterministic signals before calling an LLM.
-   Optional LLM classification may recommend a document category or
    chunking policy, but must return a constrained structured response
    validated against a schema.
-   The system must have a safe default policy if classification fails
    or confidence is low.
-   Record the reason and signals behind the selected policy.

### FR-07: Chunking policy engine

-   Implement a policy registry with configurable rules.
-   Initial strategies:
    -   recursive text splitting for ordinary prose
    -   heading/section-aware splitting for structured documents
    -   slide-based splitting for presentations
    -   sheet/table/row-aware splitting for spreadsheets
    -   layout-aware splitting for OCR documents
-   Support configurable target chunk size and overlap, measured
    consistently (prefer token-aware sizing where available).
-   Preserve meaningful boundaries where possible.
-   Do not split table rows or structured records arbitrarily when a
    table-aware representation is available.
-   Attach document ID, tenant ID, chunk index, source location,
    strategy, and policy version to every chunk.
-   Store a stable chunk identifier to support idempotent reprocessing.
-   Allow policy overrides through administrator configuration;
    per-upload overrides are optional and should not be required for the
    default flow.

### FR-08: Embedding generation

-   Define an embedding-provider interface.
-   Configure provider and model through environment/configuration, not
    hard-coded values.
-   Generate one embedding per chunk.
-   Batch embedding requests where supported.
-   Handle provider rate limits, timeouts, transient errors, and retry
    policies.
-   Validate vector dimensions and ensure they match the configured
    vector collection.
-   Record model/provider name and version with ingestion metadata.
-   Never log API keys or sensitive document text.

### FR-09: Vector storage and metadata

-   Use Qdrant as the initial vector database.
-   Store vector plus chunk text or a secure reference to chunk content,
    subject to the chosen storage design.
-   Include tenant ID, document ID, chunk ID, source location, filename,
    content type, strategy, and model metadata.
-   Enforce tenant filters in all vector search operations that are
    implemented.
-   Use deterministic IDs or upsert semantics to avoid duplicate vectors
    on retries.
-   Define deletion behavior for a document and all its chunks.
-   Keep the vector database abstraction replaceable.

### FR-10: Background jobs and status

-   Upload API must return promptly after file storage and job creation;
    heavy processing must run asynchronously.
-   Use a background queue (initial recommendation: Celery + Redis for
    local development; keep queue adapter replaceable).
-   Track stages: uploaded, validating, queued, extracting, analyzing,
    chunking, embedding, indexing, completed, failed, cancelled.
-   Track stage timestamps, retry count, and sanitized error details.
-   Support bounded retries for transient errors.
-   Do not retry permanent errors such as unsupported or corrupt files
    indefinitely.
-   Make each stage idempotent where practical.

### FR-11: Portal status and document details

-   Show document name, upload time, size, detected type, status, and
    processing summary.
-   Show progress by stage; do not invent percentage completion when the
    backend cannot measure it.
-   Show actionable error messages without exposing stack traces or
    internal secrets.
-   Provide a document detail view with extraction/chunking summary.
-   Provide retry for eligible failures and delete action if included in
    MVP.

### FR-12: Observability and audit

-   Use structured application logs with correlation ID, tenant ID,
    document ID, and job ID where safe.
-   Record stage duration, pages/elements processed, chunks created,
    embedding latency, token usage/cost if provider exposes it, retries,
    and failures.
-   Add metrics for queue depth, job throughput, stage latency, failure
    rate, and worker health.
-   Keep sensitive text, credentials, and personal data out of logs by
    default.
-   Maintain an audit trail for upload, processing, retry, and delete
    actions.

## 9. Non-functional requirements

### Security and privacy

-   Tenant isolation is mandatory, not a later enhancement.
-   Use private object storage and short-lived authorized access where
    needed.
-   Store secrets in environment variables locally and a secrets manager
    in production.
-   Apply least-privilege service permissions.
-   Validate all inputs and sanitize displayed filenames.
-   Configure data retention and deletion policies.
-   Do not send document content to an external LLM or embedding
    provider unless that provider is explicitly configured and approved
    for the deployment.

### Reliability

-   Queue-based processing must survive API process restarts.
-   Jobs must be retryable without creating duplicate chunks or vectors.
-   Failures must be stage-specific and diagnosable.
-   Partial failures must not be reported as completed.

### Performance

-   Upload API should respond after durable storage and job enqueueing,
    not after full ingestion.
-   Use streaming uploads where appropriate.
-   Process large files in bounded memory where possible.
-   Use batch embedding requests when supported.
-   Define measurable performance targets after baseline testing; do not
    claim throughput before benchmarking.

### Maintainability

-   Separate API, orchestration, extractors, analyzers, chunkers,
    embedding providers, vector stores, and persistence.
-   Use typed interfaces and schema validation.
-   Add unit, integration, and end-to-end tests.
-   Keep configuration out of business logic.

### Accessibility and usability

-   Provide clear upload and processing states.
-   Make errors understandable and actionable.
-   Ensure basic keyboard accessibility and responsive layout.

## 10. Suggested technical architecture

### Frontend

-   React + TypeScript for a production-oriented portal.
-   If rapid MVP delivery is preferred, Streamlit may be used
    temporarily, but keep backend APIs independent of the UI.

### Backend

-   Python + FastAPI.
-   Pydantic schemas for request/response validation.
-   SQLAlchemy or SQLModel for relational persistence.
-   PostgreSQL for users, tenants, documents, jobs, and audit records.

### Processing

-   Celery + Redis initially.
-   Separate worker process from API process.
-   Docling as the preferred unified document parsing candidate, with
    format-specific adapters where needed.
-   OCR adapter for scanned documents.
-   LangChain text splitters may be used for suitable text strategies,
    with custom table/slide-aware chunkers where required.

### Storage

-   Local filesystem or MinIO for local development behind an
    object-storage interface.
-   S3-compatible object storage for production.
-   Qdrant for vector storage.
-   PostgreSQL for application metadata and job state.

### Embeddings

-   Provider interface with one configured implementation initially.
-   A local Sentence Transformers model may be used for local
    development; external API providers can be added through adapters.
-   Document and query embedding models must be compatible.

### Deployment

-   Docker Compose for local development.
-   Separate services for frontend, API, worker, Redis, PostgreSQL,
    Qdrant, and object storage.
-   Production cloud deployment is outside the MVP unless explicitly
    agreed.

## 11. Data model (initial proposal)

### Tenant

-   id
-   name
-   created_at
-   status

### User

-   id
-   tenant_id
-   email
-   password_hash or external_identity_id
-   role
-   created_at
-   status

### Document

-   id
-   tenant_id
-   uploaded_by
-   original_filename
-   storage_key
-   detected_mime_type
-   detected_format
-   file_size_bytes
-   checksum
-   status
-   extractor_name
-   extractor_version
-   chunking_strategy
-   chunking_policy_version
-   embedding_provider
-   embedding_model
-   created_at
-   updated_at
-   error_code
-   sanitized_error_message

### IngestionJob

-   id
-   tenant_id
-   document_id
-   status
-   current_stage
-   retry_count
-   started_at
-   completed_at
-   created_at
-   correlation_id

### Chunk

-   id
-   tenant_id
-   document_id
-   chunk_index
-   text or secure content reference
-   source_location JSON
-   token_count
-   strategy
-   created_at

### AuditEvent

-   id
-   tenant_id
-   actor_user_id
-   document_id
-   job_id
-   event_type
-   safe_details JSON
-   created_at

The vector database should store matching tenant/document/chunk
identifiers and the metadata needed for filtered retrieval. Avoid
treating the vector store as the only source of truth for application
state.

## 12. API outline

The following is an initial contract; adjust it consistently during
implementation.

-   `POST /api/v1/documents` --- upload one or more documents; returns
    document/job identifiers.
-   `GET /api/v1/documents` --- list only documents visible to the
    authenticated tenant.
-   `GET /api/v1/documents/{document_id}` --- document details and
    processing summary.
-   `GET /api/v1/jobs/{job_id}` --- job status and stage history.
-   `POST /api/v1/documents/{document_id}/retry` --- retry eligible
    failed ingestion.
-   `DELETE /api/v1/documents/{document_id}` --- delete document,
    chunks, vectors, and associated stored file according to retention
    policy.
-   `GET /api/v1/health` --- health/readiness checks, with no sensitive
    details.

All endpoints must enforce authentication and tenant authorization. Do
not accept a tenant ID as proof of access.

## 13. Acceptance criteria

The MVP is accepted when:

1.  An authenticated user can upload each supported format.
2.  Invalid, unsupported, corrupt, and oversized files are rejected with
    clear errors.
3.  Actual file type is validated rather than trusting the extension.
4.  Each supported format is routed to its intended extractor.
5.  Extracted output is normalized and retains source references where
    available.
6.  The system selects a chunking policy using documented rules.
7.  Chunk output includes stable IDs and required metadata.
8.  Embeddings are generated and stored in Qdrant.
9.  A repeated/retried job does not create duplicate vectors.
10. The UI shows accurate job status and stage-specific failures.
11. Tenant A cannot list, inspect, retry, delete, or retrieve Tenant B's
    documents or vectors.
12. Logs and errors do not expose secrets or raw sensitive document
    contents.
13. Automated tests cover core routing, extraction adapters, chunking,
    tenant isolation, retry/idempotency, and API behavior.
14. A developer can start the complete local environment using
    documented commands.

## 14. Test strategy

-   Unit tests for file detection, routing, policy selection, chunk IDs,
    metadata generation, and status transitions.
-   Fixture-based extraction tests for each supported format, including
    a scanned PDF fixture.
-   Chunking tests for headings, tables, slides, spreadsheets, and
    ordinary prose.
-   Integration tests for PostgreSQL, object storage, queue, embedding
    adapter, and Qdrant.
-   Security tests for cross-tenant access, spoofed MIME/extension, path
    traversal filenames, oversized files, and malformed inputs.
-   Retry tests proving idempotent vector upserts.
-   End-to-end test from upload through indexed status.
-   Manual review of extraction quality on representative documents.

## 15. Risks and mitigations

  -----------------------------------------------------------------------
  Risk                                Mitigation
  ----------------------------------- -----------------------------------
  Poor extraction from unusual        Use extraction warnings,
  layouts                             representative tests, OCR/layout
                                      adapters, and human review

  Wrong chunking policy               Use deterministic signals, policy
                                      registry, safe defaults, and
                                      evaluation

  LLM misclassification               Constrained schema, confidence
                                      threshold, deterministic fallback

  Duplicate chunks on retries         Stable IDs, idempotent upserts,
                                      job/stage design

  Cross-tenant data leakage           Server-derived tenant context and
                                      mandatory filters/access tests

  Large or hostile files              Limits, timeouts, private storage,
                                      scanning, sandboxed processing

  Provider outage or rate limit       Bounded retries, backoff, provider
                                      abstraction

  High embedding cost                 Batching, deduplication, usage
                                      metrics, configurable model
  -----------------------------------------------------------------------

## 16. Product metrics

Track at minimum: - Upload success rate. - Ingestion completion and
failure rates. - Average and percentile processing duration by stage and
file type. - Extraction warning rate. - Chunks generated per document. -
Embedding latency and provider errors. - Retry rate. - Cost per document
where measurable. - User-visible failure rate.

## 17. Delivery milestones

### Milestone 1 --- Foundation

-   Repository structure, Docker Compose, FastAPI, database models,
    object storage abstraction, authentication/tenant context.

### Milestone 2 --- Upload and job orchestration

-   Upload portal, secure validation, document/job records, queue,
    status endpoint and UI.

### Milestone 3 --- Extraction

-   PDF, DOCX, PPTX, XLSX, CSV, TXT/Markdown adapters and normalized
    representation.

### Milestone 4 --- Analysis and chunking

-   Structure detection, policy registry, initial chunking strategies,
    metadata and stable chunk IDs.

### Milestone 5 --- Embedding and indexing

-   Embedding adapter, Qdrant integration, idempotent upsert, deletion
    workflow.

### Milestone 6 --- Hardening

-   Tenant-isolation tests, retries, observability, error handling,
    security checks, documentation and end-to-end tests.

## 18. Open decisions

The implementation agent should document assumptions and choose
conservative defaults for: - React vs Streamlit for the first UI. -
Local embedding model vs external provider. - Exact maximum file size
and page limits. - Whether extracted chunk text is stored in PostgreSQL,
object storage, or Qdrant payload. - Authentication provider. - OCR
engine and language support. - Retention and deletion policy. - Whether
LLM-based document classification is enabled in MVP.

Do not block initial implementation on optional enterprise features.
Record decisions in `docs/decisions/` and keep integrations replaceable.
