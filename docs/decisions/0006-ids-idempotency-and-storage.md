# ADR-0006: Stable IDs, idempotency and chunk-text storage

**Status:** Proposed — 2026-12-11

## Context
Retries must not duplicate chunks or vectors. The PRD leaves open where chunk text lives.

## Decision
- `document_id`, `job_id`: UUIDv4 generated server-side. Storage key: `tenants/{tenant_id}/documents/{document_id}/original` (the filename is never part of the path).
- `chunk_id` = UUIDv5 over `tenant_id:document_id:policy_id@policy_version:chunk_index`; used as both the Postgres primary key and the Qdrant point ID. Each chunk also stores a SHA-256 `content_hash`.
- Indexing a document: upsert all points, then delete this document's points whose IDs are not in the new set; replace chunk rows in a single transaction. Mark `completed` only after both succeed.
- Chunk text is stored in Postgres (source of truth, tenant-scoped) **and** in the Qdrant payload, so downstream retrieval doesn't need a second lookup. Both stores are tenant-scoped; deleting a document removes both.
- Duplicate uploads: same tenant + uploader + SHA-256 + not deleted → return the existing document with `duplicate: true`. No deduplication across users or tenants.

## Consequences
Re-running any job converges to the same state. Changing chunking policy version produces new IDs and stale vectors are removed in the same indexing step.
