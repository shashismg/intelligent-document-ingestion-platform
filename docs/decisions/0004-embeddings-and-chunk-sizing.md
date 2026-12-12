# ADR-0004: Local embeddings and token-aware chunk sizing

**Status:** Accepted — 2026-12-11

## Context
The basic demo must run without paid credentials. The PRD forbids sending document content to external providers unless they are explicitly configured. Sentence Transformers needs PyTorch.

## Decision
- `EmbeddingProvider` protocol: `name`, `model`, `dimension`, `max_input_tokens`, `embed_documents(texts) -> list[vector]`, with typed transient/permanent errors.
- Default provider: `fastembed` (ONNX Runtime, CPU) with `BAAI/bge-small-en-v1.5` (384-d, 512-token limit). Model and provider come from settings. The model is baked into the worker image; on the host, `EMBEDDING_CACHE_PATH` points to a prepared directory and nothing is downloaded at runtime.
- Batching: configurable batch size; vector dimension checked against both the provider and the Qdrant collection before upsert (`EMBEDDING_DIMENSION_MISMATCH` is permanent).
- Token counting uses the embedding model's tokenizer, so `CHUNK_TARGET_TOKENS` (default 400) and `CHUNK_OVERLAP_TOKENS` (default 50) stay under the model limit.
- Changing the model requires a new collection name (the collection name includes the model slug and dimension), so vectors from different models never mix.

## Consequences
The model (about 65 MB) is downloaded by `app.fetch_models`. Vectors of an earlier model are removed when a document is indexed again or deleted; documents that are not reprocessed stay in the old collection. Unit tests use a deterministic fake provider defined in the test suite only.
