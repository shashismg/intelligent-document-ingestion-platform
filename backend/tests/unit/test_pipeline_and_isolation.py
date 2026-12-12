"""Upload to indexed through the API and the real pipeline: idempotency, retry, deletion and
tenant isolation. Only the embedding model is a test double."""

import uuid
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.models import AuditEvent, Chunk, Document, IngestionJob, JobStageEvent, User
from app.models.enums import UserRole
from app.services.ingestion.pipeline import PipelineContext
from app.services.ingestion.runner import PipelineRunner, RunOutcome
from app.services.storage import LocalFileStorage, StorageError
from app.services.vector_store import VectorStoreError
from app.services.vector_store.qdrant import QdrantVectorStore
from tests.conftest import FakeEmbedder, RecordingQueue

Process = Callable[[], list[RunOutcome]]
Headers = dict[str, str]
MARKDOWN = (
    "# Handbook\n\nWelcome to the handbook.\n\n## Leave\n\n"
    + " ".join(f"Leave rule {i} applies to all staff." for i in range(20))
    + "\n\n## Travel\n\nBook early.\n\n| Item | Limit |\n|---|---|\n| Hotel | 120 |\n"
).encode()
API = "/api/v1"


@pytest.fixture
def people(make_user: Callable[..., User], login: Callable[[str], Headers]) -> dict[str, Headers]:
    make_user("acme", "alice@acme.example")
    make_user("acme", "bob@acme.example")
    make_user("acme", "admin@acme.example", UserRole.TENANT_ADMIN)
    make_user("globex", "eve@globex.example", UserRole.TENANT_ADMIN)
    make_user("ops", "root@ops.example", UserRole.PLATFORM_ADMIN)
    return {
        n: login(f"{n}@{t}.example")
        for n, t in (
            ("alice", "acme"), ("bob", "acme"), ("admin", "acme"), ("eve", "globex"),
            ("root", "ops"),
        )
    }  # fmt: skip


@pytest.fixture
def upload(client: TestClient) -> Callable[..., dict[str, Any]]:
    def _upload(headers: Headers, data: bytes = MARKDOWN, name: str = "h.md") -> dict[str, Any]:
        resp = client.post(
            f"{API}/documents", headers=headers, files=[("files", (name, data, "text/plain"))]
        )
        result: dict[str, Any] = resp.json()["results"][0]
        assert result["outcome"] == "accepted", result
        return result

    return _upload


def detail(client: TestClient, headers: Headers, document_id: str) -> dict[str, Any]:
    resp = client.get(f"{API}/documents/{document_id}", headers=headers)
    assert resp.status_code == 200
    body: dict[str, Any] = resp.json()
    return body


def rows(factory: sessionmaker[Session], model: Any) -> int:
    with factory() as s:
        return s.scalar(select(func.count()).select_from(model)) or 0


def tenant_of(factory: sessionmaker[Session], document_id: str) -> uuid.UUID:
    with factory() as s:
        return s.get_one(Document, uuid.UUID(document_id)).tenant_id


# --- end to end ------------------------------------------------------------------------------


def test_upload_to_indexed(
    client: TestClient, people: dict[str, Headers], upload: Any, process: Process,
    vector_store: QdrantVectorStore, session_factory: sessionmaker[Session],
    json_logs: Callable[[], list[dict[str, Any]]],
) -> None:  # fmt: skip
    doc_id = upload(people["alice"])["document_id"]
    assert process() == [RunOutcome.COMPLETED]

    body = detail(client, people["alice"], doc_id)
    assert body["status"] == "completed" and body["error"] is None
    assert [s["status"] for s in body["job"]["stages"]][-7:] == [
        "validating", "extracting", "analyzing", "chunking", "embedding", "indexing", "completed",
    ]  # fmt: skip
    decision = body["chunking_decision"]
    assert (body["chunking_strategy"], decision["rule"]) == ("section", "clear_headings")
    assert decision["signals"]["heading_count"] == 3
    assert body["extraction_summary"]["elements_by_type"]["table"] == 1
    assert body["embedding_model"] == "test/fake"

    page = client.get(f"{API}/documents/{doc_id}/chunks?limit=100", headers=people["alice"]).json()
    count = body["chunk_count"]
    assert count == page["total"] == len(page["items"]) > 3
    assert [c["index"] for c in page["items"]] == list(range(count))
    table = next(c for c in page["items"] if "Item: Hotel | Limit: 120" in c["text"])
    assert table["source"]["heading_path"] == ["Handbook", "Travel"]
    assert vector_store.count_document(tenant_of(session_factory, doc_id), uuid.UUID(doc_id)) == (
        count
    )
    logs = str(json_logs())
    assert "Leave rule" not in logs and "Welcome to the handbook" not in logs


@pytest.mark.docling
@pytest.mark.parametrize(
    "name,strategy,expected,why_extractor,why_chunking",
    [
        ("annual-report.pdf", None, "Annual Sales Report", "OCR) was not needed", "headings"),
        (
            "scanned-delivery-note.pdf",
            "layout_ocr",
            "DELIVERY NOTE",
            "All pages are scanned images",
            "100% of the text was recognised",
        ),
        (
            "travel-policy.docx",
            "section",
            "Category: Meals | Daily limit: 60",
            "Word document",
            "4 headings",
        ),
        ("project-kickoff.pptx", "slide", "accessibility audit", "presentation", "one idea"),
        ("department-budget.xlsx", "table_rows", "Sheet: ", "Excel workbook", "table row"),
        ("product-inventory.csv", "table_rows", " | ", "CSV file", "table row"),
        ("employee-handbook.md", "section", ">", "Markdown", "headings"),
        ("meeting-notes.txt", "recursive_text", "eeting", "plain text", "no headings"),
    ],
)
def test_every_sample_document_is_indexed(
    client: TestClient, people: dict[str, Headers], upload: Any, process: Process,
    name: str, strategy: str | None, expected: str, why_extractor: str, why_chunking: str,
) -> None:  # fmt: skip
    from pathlib import Path

    pytest.importorskip("docling")
    if not Path("models_cache/docling").exists():
        pytest.skip("models missing (run: python -m app.fetch_models)")
    data = (Path("../sample_documents") / name).read_bytes()
    doc_id = upload(people["alice"], data, name)["document_id"]
    assert process() == [RunOutcome.COMPLETED], detail(client, people["alice"], doc_id)["error"]
    body = detail(client, people["alice"], doc_id)
    assert strategy is None or body["chunking_strategy"] == strategy
    assert why_extractor in body["extractor_reason"]
    assert why_chunking in body["chunking_decision"]["reason"]
    assert body["embedding_reason"]
    page = client.get(f"{API}/documents/{doc_id}/chunks?limit=100", headers=people["alice"]).json()
    assert expected in "\n".join(c["text"] for c in page["items"])


# --- retry and idempotency ---


def test_crash_after_indexing_then_retry_does_not_multiply(
    client: TestClient, people: dict[str, Headers], upload: Any, process: Process,
    runner: PipelineRunner, vector_store: QdrantVectorStore, queue: RecordingQueue,
    session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    doc_id = upload(people["alice"])["document_id"]
    tenant = tenant_of(session_factory, doc_id)
    index_stage: Any = runner.stages[-1]
    real_run = index_stage.run
    written: list[int] = []

    def write_then_die(ctx: PipelineContext) -> Any:
        result = real_run(ctx)
        written.append(vector_store.count_document(tenant, uuid.UUID(doc_id)))
        if len(written) == 1:
            raise MemoryError
        return result

    monkeypatch.setattr(index_stage, "run", write_then_die)
    assert process() == [RunOutcome.FAILED]
    body = detail(client, people["alice"], doc_id)
    assert body["status"] == "failed" and body["chunk_count"] is None  # never "completed"
    assert rows(session_factory, Chunk) == 0

    assert client.post(f"{API}/documents/{doc_id}/retry", headers=people["alice"]).status_code == (
        202
    )
    assert process() == [RunOutcome.COMPLETED]
    count = detail(client, people["alice"], doc_id)["chunk_count"]
    assert written == [count, count]
    assert vector_store.count_document(tenant, uuid.UUID(doc_id)) == count
    assert rows(session_factory, Chunk) == count


def test_vector_store_outage_is_retried_automatically(
    client: TestClient, people: dict[str, Headers], upload: Any, process: Process,
    vector_store: QdrantVectorStore, monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    doc_id = upload(people["alice"])["document_id"]
    real = vector_store.index_document
    calls = []

    def flaky(*args: Any) -> None:
        calls.append(1)
        if len(calls) < 3:
            raise VectorStoreError("down", transient=True)
        real(*args)

    monkeypatch.setattr(vector_store, "index_document", flaky)
    assert process() == [RunOutcome.RETRYING, RunOutcome.RETRYING, RunOutcome.COMPLETED]
    job = detail(client, people["alice"], doc_id)["job"]
    assert job["retry_count"] == 2 and job["attempt"] == 3


def test_reuploading_returns_the_same_document(
    client: TestClient, people: dict[str, Headers], upload: Any, process: Process,
    queue: RecordingQueue,
) -> None:  # fmt: skip
    doc_id = upload(people["alice"])["document_id"]
    process()
    again = client.post(
        f"{API}/documents", headers=people["alice"], files=[("files", ("x.md", MARKDOWN))]
    ).json()["results"][0]
    assert (again["outcome"], again["document_id"]) == ("duplicate", doc_id)
    assert queue.jobs == []


# --- deletion ---


def test_delete_removes_everything_and_allows_a_new_upload(
    client: TestClient, people: dict[str, Headers], upload: Any, process: Process,
    vector_store: QdrantVectorStore, storage: LocalFileStorage,
    session_factory: sessionmaker[Session],
) -> None:  # fmt: skip
    doc_id = upload(people["alice"])["document_id"]
    keep = upload(people["bob"])["document_id"]  # the same file, another user
    process()
    tenant = tenant_of(session_factory, doc_id)
    with session_factory() as s:
        key = s.get_one(Document, uuid.UUID(doc_id)).storage_key
    assert storage.exists(key)

    assert client.delete(f"{API}/documents/{doc_id}", headers=people["alice"]).status_code == 204
    assert client.get(f"{API}/documents/{doc_id}", headers=people["alice"]).status_code == 404
    assert client.delete(f"{API}/documents/{doc_id}", headers=people["alice"]).status_code == 404
    assert vector_store.count_document(tenant, uuid.UUID(doc_id)) == 0
    assert not storage.exists(key)
    assert vector_store.count_document(tenant, uuid.UUID(keep)) > 0
    for model in (Chunk, JobStageEvent, IngestionJob):
        with session_factory() as s:
            owners = {r.document_id for r in s.scalars(select(model)) if hasattr(r, "document_id")}
        assert uuid.UUID(doc_id) not in owners
    assert rows(session_factory, IngestionJob) == 1
    with session_factory() as s:
        events = s.scalars(
            select(AuditEvent.event_type).where(AuditEvent.document_id == uuid.UUID(doc_id))
        ).all()
    assert "document.deleted" in events  # the audit trail survives

    assert upload(people["alice"])["document_id"] != doc_id


@pytest.mark.parametrize("broken", ["vectors", "file"])
def test_incomplete_deletion_is_reported_and_can_be_repeated(
    client: TestClient, people: dict[str, Headers], upload: Any, process: Process, broken: str,
    vector_store: QdrantVectorStore, storage: LocalFileStorage, monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    doc_id = upload(people["alice"])["document_id"]
    process()

    def fail(*_: Any) -> None:
        if broken == "vectors":
            raise VectorStoreError("secret host down", transient=True)
        raise StorageError("secret host down")

    with monkeypatch.context() as m:
        if broken == "vectors":
            m.setattr(vector_store, "delete_document", fail)
        else:
            m.setattr(storage, "delete", fail)
        resp = client.delete(f"{API}/documents/{doc_id}", headers=people["alice"])
        assert resp.status_code == 503 and resp.json()["error"]["code"] == "DELETE_INCOMPLETE"
        assert "secret" not in resp.text
    assert client.get(f"{API}/documents/{doc_id}", headers=people["alice"]).status_code == 200
    assert client.delete(f"{API}/documents/{doc_id}", headers=people["alice"]).status_code == 204


@pytest.mark.parametrize("action", ["delete", "cancel"])
def test_delete_or_cancel_while_indexing_leaves_no_vectors(
    client: TestClient, people: dict[str, Headers], upload: Any, process: Process, action: str,
    runner: PipelineRunner, vector_store: QdrantVectorStore,
    session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    doc_id = upload(people["alice"])["document_id"]
    tenant = tenant_of(session_factory, doc_id)
    index_stage: Any = runner.stages[-1]
    real_run = index_stage.run

    def interrupted(ctx: PipelineContext) -> Any:
        result = real_run(ctx)
        assert vector_store.count_document(tenant, uuid.UUID(doc_id)) > 0
        if action == "delete":
            resp = client.delete(f"{API}/documents/{doc_id}", headers=people["alice"])
        else:
            resp = client.post(f"{API}/documents/{doc_id}/cancel", headers=people["alice"])
        assert resp.status_code in (200, 204)
        real_run(ctx)  # the write that was already on its way
        return result

    monkeypatch.setattr(index_stage, "run", interrupted)
    assert process() == [RunOutcome.ABANDONED]
    assert vector_store.count_document(tenant, uuid.UUID(doc_id)) == 0
    assert rows(session_factory, Chunk) == 0


# --- tenant isolation ---


def test_other_tenants_and_users_cannot_reach_a_document(
    client: TestClient, people: dict[str, Headers], upload: Any, process: Process,
) -> None:  # fmt: skip
    result = upload(people["alice"])
    doc_id, job_id = result["document_id"], result["job_id"]
    process()
    requests = [
        ("GET", f"/documents/{doc_id}"),
        ("GET", f"/documents/{doc_id}/chunks"),
        ("POST", f"/documents/{doc_id}/retry"),
        ("POST", f"/documents/{doc_id}/cancel"),
        ("DELETE", f"/documents/{doc_id}"),
        ("GET", f"/jobs/{job_id}"),
    ]
    acme = client.get(f"{API}/auth/me", headers=people["alice"]).json()["tenant_id"]
    for who in ("eve", "bob", "root"):  # other tenant's admin, a colleague, platform admin
        headers = {**people[who], "X-Tenant-ID": acme}
        for method, path in requests:
            resp = client.request(method, f"{API}{path}?tenant_id={acme}", headers=headers)
            expected = 403 if who == "root" and path.endswith("/chunks") else 404
            assert resp.status_code == expected, (who, method, path)
            assert "h.md" not in resp.text
        listing = client.get(f"{API}/documents?tenant_id={acme}", headers=headers).json()
        assert (listing["items"], listing["total"]) == ([], 0)
    for method, path in requests:
        assert client.request(method, f"{API}{path}").status_code == 401

    assert client.get(f"{API}/documents/{doc_id}", headers=people["alice"]).status_code == 200
    admin = client.get(f"{API}/documents/{doc_id}/chunks", headers=people["admin"])
    assert admin.status_code == 200 and admin.json()["total"] > 0


def test_same_file_in_two_tenants_stays_separate(
    client: TestClient, people: dict[str, Headers], upload: Any, process: Process,
    vector_store: QdrantVectorStore, embedder: FakeEmbedder,
    session_factory: sessionmaker[Session],
) -> None:  # fmt: skip
    ours = upload(people["alice"])["document_id"]
    theirs = upload(people["eve"])["document_id"]
    assert ours != theirs
    assert process() == [RunOutcome.COMPLETED] * 2
    tenant = tenant_of(session_factory, ours)
    other = tenant_of(session_factory, theirs)
    with session_factory() as s:
        text = s.scalars(select(Chunk.text).where(Chunk.tenant_id == other)).first()
    query = embedder.embed([text or ""])[0]
    hits = vector_store.search(embedder.space, tenant, query, limit=100)
    assert hits and {h.payload["document_id"] for h in hits} == {ours}

    assert client.delete(f"{API}/documents/{ours}", headers=people["alice"]).status_code == 204
    assert detail(client, people["eve"], theirs)["status"] == "completed"
    assert vector_store.count_document(other, uuid.UUID(theirs)) > 0
