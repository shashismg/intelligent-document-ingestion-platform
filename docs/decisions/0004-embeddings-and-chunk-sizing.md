# ADR-0004: Local embeddings and token-aware chunk sizing

**Status:** Accepted — 2026-12-11

## Context
The basic demo must run without paid credentials. The PRD forbids sending document content to external providers unless they are explicitly configured. Sentence Transformers needs PyTorch.

## Decision
- `EmbeddingProvider` protocol: `name`, `model`, `dimension`, `max_input_tokens`, `embed_documents(texts) -> list[vector]`, with typed transient/permanent errors.
- Default provider: `fastembed` (ONNX Runtime, CPU) with `BAAI/bge-small-en-v1.5` (384-d, 512-token limit). Model and provider come from settings. The model cache directory is configurable and mounted as a volume.
- Batching: configurable batch size; vector dimension checked against both the provider and the Qdrant collection before upsert (`EMBEDDING_DIMENSION_MISMATCH` is permanent).
- Token counting uses the embedding model's tokenizer, so `CHUNK_TARGET_TOKENS` (default 400) and `CHUNK_OVERLAP_TOKENS` (default 50) stay under the model limit.
- Changing the model requires a new collection name (the collection name includes the model slug and dimension), so vectors from different models never mix.

## Consequences
First worker start downloads about 130 MB of model files (cacheable). Unit tests use a deterministic fake provider defined in the test suite only.
