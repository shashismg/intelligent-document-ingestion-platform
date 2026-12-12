"""Embedding provider, vector store adapter and the two stages that use them."""

import math
import threading
import uuid
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest
from qdrant_client import QdrantClient

from app.core.config import Settings
from app.services.chunking.models import ChunkDraft, ChunkSource, PolicyId, to_records
from app.services.detection.formats import DocumentFormat
from app.services.embeddings import EmbeddingError, EmbeddingSpace, build_embedding_provider
from app.services.ingestion.errors import ConfigurationError, TransientError
from app.services.ingestion.pipeline import PipelineContext
from app.services.ingestion.stages.chunk import ChunkStage
from app.services.ingestion.stages.embed import EmbedStage
from app.services.ingestion.stages.index import IndexStage
from app.services.vector_store import VectorPoint, VectorStoreError, build_vector_store
from app.services.vector_store.qdrant import QdrantVectorStore
from tests.conftest import FakeEmbedder

A, B = uuid.UUID(int=0xA), uuid.UUID(int=0xB)
DOC = uuid.UUID(int=0xD)
MODELS = Path("models_cache/embeddings")
SPACE = EmbeddingSpace("fake", "Test/Model-1.5", 3)


def points(n: int, start: int = 0, **payload: Any) -> list[VectorPoint]:
    return [
        VectorPoint(uuid.uuid5(DOC, str(i)), [1.0, i / 10, 0.5], {"chunk_index": i, **payload})
        for i in range(start, start + n)
    ]


# --- Qdrant adapter ------------------------------------------------------------------------


def test_indexing_twice_gives_the_same_points(vector_store: QdrantVectorStore) -> None:
    for _ in range(2):
        vector_store.index_document(SPACE, A, DOC, points(300))  # several batches
    assert vector_store.count_document(A, DOC) == 300


def test_reindexing_removes_stale_points_of_this_document_only(
    vector_store: QdrantVectorStore,
) -> None:
    other = uuid.UUID(int=0xE)
    vector_store.index_document(SPACE, A, DOC, points(10))
    vector_store.index_document(
        SPACE, A, other, [VectorPoint(uuid.uuid4(), [1, 1, 1], {}) for _ in range(4)]
    )
    vector_store.index_document(SPACE, A, DOC, points(3, start=8))
    assert vector_store.count_document(A, DOC) == 3
    assert vector_store.count_document(A, other) == 4


def test_search_and_delete_never_cross_tenants(vector_store: QdrantVectorStore) -> None:
    vector_store.index_document(SPACE, A, DOC, points(2))
    theirs = [VectorPoint(uuid.uuid4(), [1.0, 0.0, 0.5], {"text": "b"}) for _ in range(5)]
    vector_store.index_document(SPACE, B, DOC, theirs)  # even with the same document ID

    hits = vector_store.search(SPACE, A, [1.0, 0.0, 0.5], limit=50)
    assert len(hits) == 2 and {h.payload["tenant_id"] for h in hits} == {str(A)}
    assert vector_store.search(SPACE, uuid.uuid4(), [1.0, 0.0, 0.5]) == []

    vector_store.delete_document(A, DOC)
    assert vector_store.count_document(A, DOC) == 0
    assert vector_store.count_document(B, DOC) == 5


def test_payload_cannot_forge_the_tenant(vector_store: QdrantVectorStore) -> None:
    vector_store.index_document(SPACE, A, DOC, points(1, tenant_id=str(B), document_id="x"))
    assert vector_store.search(SPACE, B, [1.0, 0.0, 0.5]) == []
    assert vector_store.count_document(A, DOC) == 1


def test_changing_the_model_moves_the_document(vector_store: QdrantVectorStore) -> None:
    newer = EmbeddingSpace("fake", "other", 2)
    assert vector_store.collection_name(SPACE) == "chunks__test-model-1-5__3"
    vector_store.index_document(SPACE, A, DOC, points(3))
    vector_store.index_document(newer, A, DOC, [VectorPoint(uuid.uuid4(), [1, 1], {})])
    assert vector_store.search(SPACE, A, [1, 1, 1]) == []
    assert vector_store.count_document(A, DOC) == 1


def test_wrong_dimensions_are_refused(vector_store: QdrantVectorStore) -> None:
    with pytest.raises(VectorStoreError) as exc:
        vector_store.index_document(SPACE, A, DOC, [VectorPoint(uuid.uuid4(), [1, 1], {})])
    assert (exc.value.code, exc.value.transient) == ("EMBEDDING_DIMENSION_MISMATCH", False)

    from qdrant_client import models

    vector_store.client.create_collection(
        vector_store.collection_name(SPACE),
        vectors_config=models.VectorParams(size=7, distance=models.Distance.COSINE),
    )
    with pytest.raises(VectorStoreError, match="another vector size"):
        vector_store.index_document(SPACE, A, DOC, points(1))


def test_operations_before_first_use(vector_store: QdrantVectorStore) -> None:
    vector_store.check()
    vector_store.delete_document(A, DOC)
    assert vector_store.count_document(A, DOC) == 0
    assert vector_store.search(SPACE, A, [1, 1, 1]) == []
    with pytest.raises(ValueError, match="prefix"):
        QdrantVectorStore(QdrantClient(":memory:"), "Bad Prefix")


@pytest.fixture
def http_status() -> Iterator[Callable[[int], str]]:
    servers: list[HTTPServer] = []

    def _serve(status: int) -> str:
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                body = b'{"status":{"error":"secret detail"}}'
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_: Any) -> None:
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        servers.append(server)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{server.server_port}"

    yield _serve
    for server in servers:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("status,transient", [(503, True), (429, True), (400, False), (401, False)])
def test_http_errors_are_classified_without_details(
    http_status: Callable[[int], str], status: int, transient: bool
) -> None:
    store = build_vector_store(Settings(qdrant_url=http_status(status)))
    with pytest.raises(VectorStoreError) as exc:
        store.delete_document(A, DOC)
    assert exc.value.transient is transient
    assert "secret" not in str(exc.value)


def test_unreachable_server_is_transient() -> None:
    store = build_vector_store(Settings(qdrant_url="http://127.0.0.1:1", qdrant_timeout_s=1))
    with pytest.raises(VectorStoreError) as exc:
        store.check()
    assert (exc.value.code, exc.value.transient) == ("VECTOR_STORE_UNAVAILABLE", True)


# --- stages ---------------------------------------------------------------------------------


def context(tmp_path: Path, n: int = 10) -> PipelineContext:
    ctx = PipelineContext(
        job_id=uuid.uuid4(), tenant_id=A, document_id=DOC, attempt=1, filename="report.txt",
        storage_key="k", checksum_sha256="0" * 64, format=DocumentFormat.TXT, workdir=tmp_path,
    )  # fmt: skip
    ctx.chunks = to_records(
        [
            ChunkDraft(text=f"text {i}", token_count=2, source=ChunkSource(page_start=i + 1))
            for i in range(n)
        ],
        tenant_id=A, document_id=DOC, policy=PolicyId.RECURSIVE_TEXT,
    )  # fmt: skip
    return ctx


def test_embedding_is_batched_and_ordered(tmp_path: Path, embedder: FakeEmbedder) -> None:
    ctx = context(tmp_path)
    result = EmbedStage(embedder).run(ctx)
    assert embedder.calls == [4, 4, 2]
    assert ctx.vectors[9] == embedder.embed(["text 9"])[0]
    assert result.metrics["batches"] == 3 and result.metrics["vectors"] == 10
    fields = result.document_fields
    assert (fields["embedding_provider"], fields["embedding_model"]) == ("fake", "test/fake")
    # The reason must not suggest that the model was picked for this document.
    assert fields["embedding_reason"].startswith("All documents use the same configured model")
    assert "up to 510 tokens" in fields["embedding_reason"]
    assert "longest chunk here has 2" in fields["embedding_reason"]


@pytest.mark.parametrize(
    "transient,kind,code",
    [
        (True, TransientError, "EMBEDDING_UNAVAILABLE"),
        (False, ConfigurationError, "EMBEDDING_FAILED"),
    ],
)
def test_provider_errors(
    tmp_path: Path, embedder: FakeEmbedder, transient: bool, kind: Any, code: str
) -> None:
    embedder.error = EmbeddingError("boom", transient=transient)
    with pytest.raises(kind) as exc:
        EmbedStage(embedder).run(context(tmp_path))
    assert exc.value.code == code


@pytest.mark.parametrize(
    "answer,code",
    [
        ([[0.1] * 8], "EMBEDDING_FAILED"),  # fewer vectors than texts
        ([[0.1] * 7] * 4, "EMBEDDING_DIMENSION_MISMATCH"),
        ([[math.nan] * 8] * 4, "EMBEDDING_FAILED"),
    ],
)
def test_bad_vectors_are_refused(
    tmp_path: Path, embedder: FakeEmbedder, answer: Any, code: str, monkeypatch: Any
) -> None:
    monkeypatch.setattr(embedder, "embed", lambda _: answer)
    with pytest.raises(ConfigurationError) as exc:
        EmbedStage(embedder).run(context(tmp_path))
    assert exc.value.code == code


def test_index_stage_payload_and_compensation(
    tmp_path: Path, embedder: FakeEmbedder, vector_store: QdrantVectorStore
) -> None:
    ctx = context(tmp_path)
    EmbedStage(embedder).run(ctx)
    stage = IndexStage(vector_store, embedder.space)
    stage.run(ctx)
    hit = vector_store.search(embedder.space, A, ctx.vectors[3], limit=1)[0]
    assert hit.id == ctx.chunks[3].id
    assert hit.payload["text"] == "text 3" and hit.payload["source"]["page_start"] == 4
    assert {
        "tenant_id", "document_id", "chunk_id", "chunk_index", "filename", "content_type",
        "strategy", "policy_version", "embedding_model", "embedding_provider", "content_hash",
    } <= hit.payload.keys()  # fmt: skip
    stage.compensate(ctx)
    assert vector_store.count_document(A, DOC) == 0


def test_index_stage_maps_store_errors(tmp_path: Path, embedder: FakeEmbedder) -> None:
    ctx = context(tmp_path)
    EmbedStage(embedder).run(ctx)
    store = build_vector_store(Settings(qdrant_url="http://127.0.0.1:1", qdrant_timeout_s=1))
    with pytest.raises(TransientError) as exc:
        IndexStage(store, embedder.space).run(ctx)
    assert exc.value.code == "VECTOR_STORE_UNAVAILABLE"


# --- the real local model --------------------------------------------------------------------


def test_configuration_errors(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="unknown embedding provider"):
        build_embedding_provider(Settings(embedding_provider="magic"))
    pytest.importorskip("fastembed")
    with pytest.raises(ValueError, match="unknown embedding model"):
        build_embedding_provider(Settings(embedding_model="nobody/nothing"))
    # A prepared but empty directory must fail instead of downloading.
    provider = build_embedding_provider(Settings(embedding_cache_path=str(tmp_path)))
    with pytest.raises(EmbeddingError) as exc:
        provider.embed(["x"])
    assert not exc.value.transient
    ctx = context(tmp_path)
    ctx.document, ctx.policy = object(), PolicyId.SECTION  # type: ignore[assignment]
    with pytest.raises(ConfigurationError) as failed:
        ChunkStage(lambda: provider.token_counter(), 10).run(ctx)  # type: ignore[arg-type,return-value]
    assert failed.value.code == "EMBEDDING_FAILED"


@pytest.mark.docling
def test_real_model_finds_related_text(vector_store: QdrantVectorStore) -> None:
    pytest.importorskip("fastembed")
    if not MODELS.exists():
        pytest.skip("models missing (run: python -m app.fetch_models)")
    provider = build_embedding_provider(Settings(embedding_cache_path=str(MODELS)))
    assert provider.space.dimension == 384
    assert "67 MB" in provider.about and "English" in provider.about
    counter = provider.token_counter()
    assert counter.max_tokens == 510
    assert counter.count_many(["hello " * 900]) == [900]  # not truncated
    texts = [
        "Staff may claim hotel costs of up to 120 euros per night.",
        "The printer on the second floor is out of paper.",
        "Photosynthesis converts light into chemical energy.",
    ]
    vectors = provider.embed(texts)
    vector_store.index_document(
        provider.space, A, DOC,
        [VectorPoint(uuid.uuid4(), v, {"text": t}) for t, v in zip(texts, vectors, strict=True)],
    )  # fmt: skip
    query = provider.embed(["How much can I spend on accommodation?"])[0]
    hits = vector_store.search(provider.space, A, query, limit=1)
    assert hits[0].payload["text"] == texts[0]
