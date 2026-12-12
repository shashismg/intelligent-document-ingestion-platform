import uuid
from collections.abc import Callable
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuditEvent, Document, IngestionJob, User
from app.models.enums import UserRole
from app.services.storage import LocalFileStorage
from tests.fixtures import files

LoginFn = Callable[[str], dict[str, str]]
MakeUser = Callable[..., User]

TXT = ("notes.txt", b"Quarterly notes.\nRevenue grew.\n", "text/plain")


def upload(client: TestClient, headers: dict[str, str], *items: tuple[str, bytes, str]) -> Any:
    return client.post(
        "/api/v1/documents", headers=headers, files=[("files", item) for item in items]
    )


@pytest.fixture
def acme(make_user: MakeUser, login: LoginFn) -> dict[str, str]:
    make_user("acme", "alice@acme.example")
    return login("alice@acme.example")


def test_upload_accepts_and_records(
    client: TestClient, acme: dict[str, str], db: Session, storage: LocalFileStorage
) -> None:
    resp = upload(client, acme, TXT)
    assert resp.status_code == 202
    (result,) = resp.json()["results"]
    assert result["outcome"] == "accepted" and result["status"] == "queued"

    doc = db.get(Document, uuid.UUID(result["document_id"]))
    assert doc is not None
    assert doc.original_filename == "notes.txt"
    assert doc.detected_format == "txt" and doc.detected_mime_type == "text/plain"
    assert doc.file_size_bytes == len(TXT[1]) and len(doc.checksum_sha256) == 64
    assert doc.storage_key == f"tenants/{doc.tenant_id}/documents/{doc.id}/original"
    assert "notes" not in doc.storage_key
    with storage.open(doc.storage_key) as fh:
        assert fh.read() == TXT[1]

    job = db.scalar(select(IngestionJob).where(IngestionJob.document_id == doc.id))
    assert job is not None and str(job.id) == result["job_id"] and job.tenant_id == doc.tenant_id
    events = db.scalars(select(AuditEvent).where(AuditEvent.document_id == doc.id)).all()
    assert [e.event_type for e in events] == ["document.uploaded"]
    assert "Revenue" not in str(events[0].safe_details)


def test_list_and_detail(client: TestClient, acme: dict[str, str]) -> None:
    doc_id = upload(client, acme, TXT).json()["results"][0]["document_id"]
    listing = client.get("/api/v1/documents", headers=acme).json()
    assert listing["total"] == 1 and listing["items"][0]["id"] == doc_id
    detail = client.get(f"/api/v1/documents/{doc_id}", headers=acme).json()
    assert detail["filename"] == "notes.txt"
    assert detail["job"]["status"] == "queued"
    assert [s["status"] for s in detail["job"]["stages"]] == ["uploaded", "queued"]
    assert detail["pipeline_stages"][0] == "uploaded"
    assert detail["pipeline_stages"][-1] == "completed"


def test_multiple_files_get_individual_outcomes(client: TestClient, acme: dict[str, str]) -> None:
    resp = upload(
        client,
        acme,
        ("a.pdf", files.pdf_bytes(), "application/pdf"),
        ("fake.pdf", b"not really a pdf", "application/pdf"),
        ("b.csv", b"x,y\n1,2\n", "text/csv"),
        ("macro.docx", files.ooxml_bytes("docm"), "application/octet-stream"),
    )
    outcomes = [
        (r["filename"], r["outcome"], (r["error"] or {}).get("code"))
        for r in resp.json()["results"]
    ]
    assert outcomes == [
        ("a.pdf", "accepted", None),
        ("fake.pdf", "rejected", "FORMAT_MISMATCH"),
        ("b.csv", "accepted", None),
        ("macro.docx", "rejected", "MACRO_ENABLED"),
    ]


def test_declared_mime_type_is_not_trusted(client: TestClient, acme: dict[str, str]) -> None:
    resp = upload(client, acme, ("tool.pdf", files.EXE, "application/pdf"))
    assert resp.json()["results"][0]["error"]["code"] == "UNSUPPORTED_FORMAT"


def test_duplicate_upload_returns_existing(
    client: TestClient, acme: dict[str, str], db: Session
) -> None:
    first = upload(client, acme, TXT).json()["results"][0]
    second = upload(client, acme, ("renamed.txt", TXT[1], "text/plain")).json()["results"][0]
    assert second["outcome"] == "duplicate"
    assert second["document_id"] == first["document_id"]
    assert second["job_id"] == first["job_id"]
    assert len(db.scalars(select(Document)).all()) == 1


def test_same_file_from_another_user_is_not_merged(
    client: TestClient, acme: dict[str, str], make_user: MakeUser, login: LoginFn
) -> None:
    make_user("acme", "carol@acme.example")
    a = upload(client, acme, TXT).json()["results"][0]
    b = upload(client, login("carol@acme.example"), TXT).json()["results"][0]
    assert b["outcome"] == "accepted" and b["document_id"] != a["document_id"]


def test_traversal_filename_is_sanitized(
    client: TestClient, acme: dict[str, str], db: Session
) -> None:
    r = upload(client, acme, ("../../../etc/notes.txt", TXT[1], "text/plain")).json()["results"][0]
    assert r["filename"] == "notes.txt"
    doc = db.scalars(select(Document)).one()
    assert ".." not in doc.storage_key and "etc" not in doc.storage_key


def test_file_over_limit_rejected(app_factory: Callable[..., FastAPI], make_user: MakeUser) -> None:
    client = TestClient(app_factory(max_upload_bytes=1024), raise_server_exceptions=False)
    make_user("acme", "alice@acme.example")
    token = client.post(
        "/api/v1/auth/login",
        json={"email": "alice@acme.example", "password": "correct-horse-battery-staple"},
    ).json()
    headers = {"Authorization": f"Bearer {token['access_token']}"}
    resp = upload(
        client, headers, ("big.txt", b"x" * 1025, "text/plain"), ("ok.txt", b"small", "text/plain")
    )
    assert resp.status_code == 202
    assert [r["outcome"] for r in resp.json()["results"]] == ["rejected", "accepted"]
    assert resp.json()["results"][0]["error"]["code"] == "FILE_TOO_LARGE"


def test_request_body_over_total_limit_is_413(
    app_factory: Callable[..., FastAPI], make_user: MakeUser
) -> None:
    client = TestClient(
        app_factory(max_upload_bytes=1024, max_files_per_upload=1), raise_server_exceptions=False
    )
    make_user("acme", "alice@acme.example")
    token = client.post(
        "/api/v1/auth/login",
        json={"email": "alice@acme.example", "password": "correct-horse-battery-staple"},
    ).json()
    resp = upload(
        client,
        {"Authorization": f"Bearer {token['access_token']}"},
        ("huge.txt", b"x" * (2 * 1024 * 1024), "text/plain"),
    )
    assert resp.status_code == 413
    assert resp.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"


def test_too_many_files(app_factory: Callable[..., FastAPI], make_user: MakeUser) -> None:
    client = TestClient(app_factory(max_files_per_upload=2), raise_server_exceptions=False)
    make_user("acme", "alice@acme.example")
    token = client.post(
        "/api/v1/auth/login",
        json={"email": "alice@acme.example", "password": "correct-horse-battery-staple"},
    ).json()
    resp = upload(
        client,
        {"Authorization": f"Bearer {token['access_token']}"},
        *[(f"f{i}.txt", f"text {i}".encode(), "text/plain") for i in range(3)],
    )
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "TOO_MANY_FILES"


def test_upload_requires_auth(client: TestClient) -> None:
    assert upload(client, {}, TXT).status_code == 401
    assert client.get("/api/v1/documents").status_code == 401
    assert client.get("/api/v1/upload-policy").status_code == 401


def test_upload_requires_files(client: TestClient, acme: dict[str, str]) -> None:
    assert client.post("/api/v1/documents", headers=acme).status_code == 422


def test_upload_policy(client: TestClient, acme: dict[str, str]) -> None:
    policy = client.get("/api/v1/upload-policy", headers=acme).json()
    assert policy["max_file_bytes"] == 50 * 1024 * 1024
    assert ".pdf" in policy["allowed_extensions"] and ".exe" not in policy["allowed_extensions"]


def test_cross_tenant_isolation(
    client: TestClient, acme: dict[str, str], make_user: MakeUser, login: LoginFn
) -> None:
    doc_id = upload(client, acme, TXT).json()["results"][0]["document_id"]
    make_user("globex", "gina@globex.example", UserRole.TENANT_ADMIN)
    globex = login("gina@globex.example")
    assert client.get("/api/v1/documents", headers=globex).json()["total"] == 0
    resp = client.get(f"/api/v1/documents/{doc_id}", headers=globex)
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NOT_FOUND"
    # Same file uploaded by another tenant is a separate document, never a duplicate.
    r = upload(client, globex, TXT).json()["results"][0]
    assert r["outcome"] == "accepted" and r["document_id"] != doc_id


def test_tenant_user_sees_only_own_documents_admin_sees_all(
    client: TestClient, acme: dict[str, str], make_user: MakeUser, login: LoginFn
) -> None:
    alice_doc = upload(client, acme, TXT).json()["results"][0]["document_id"]
    make_user("acme", "bob@acme.example")
    make_user("acme", "admin@acme.example", UserRole.TENANT_ADMIN)
    bob = login("bob@acme.example")
    upload(client, bob, ("bob.md", b"# Bob\n", "text/markdown"))

    assert client.get("/api/v1/documents", headers=bob).json()["total"] == 1
    assert client.get(f"/api/v1/documents/{alice_doc}", headers=bob).status_code == 404
    admin = login("admin@acme.example")
    assert client.get("/api/v1/documents", headers=admin).json()["total"] == 2
    assert client.get(f"/api/v1/documents/{alice_doc}", headers=admin).status_code == 200


def test_list_pagination_and_status_filter(client: TestClient, acme: dict[str, str]) -> None:
    for i in range(3):
        upload(client, acme, (f"n{i}.txt", f"note {i}".encode(), "text/plain"))
    page = client.get("/api/v1/documents?limit=2&offset=0", headers=acme).json()
    assert page["total"] == 3 and len(page["items"]) == 2
    assert client.get("/api/v1/documents?status=failed", headers=acme).json()["total"] == 0
    assert client.get("/api/v1/documents?status=bogus", headers=acme).status_code == 422
    assert client.get("/api/v1/documents?limit=1000", headers=acme).status_code == 422


def test_invalid_document_id_is_422_not_500(client: TestClient, acme: dict[str, str]) -> None:
    assert client.get("/api/v1/documents/not-a-uuid", headers=acme).status_code == 422


def test_rejected_upload_is_audited_without_content(
    client: TestClient, acme: dict[str, str], db: Session
) -> None:
    upload(client, acme, ("x.pdf", b"secret words", "application/pdf"))
    (event,) = db.scalars(select(AuditEvent)).all()
    assert event.event_type == "document.upload_rejected"
    assert event.safe_details == {"error_code": "FORMAT_MISMATCH"}
