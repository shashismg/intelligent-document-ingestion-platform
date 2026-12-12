"""Upload to indexed against a running instance, over HTTP and without any test double.

    docker compose up -d --build --wait
    docker compose run --rm -e DEMO_USER_PASSWORD api python -m app.cli seed-demo
    E2E_BASE_URL=http://localhost:8080 DEMO_USER_PASSWORD=... uv run pytest tests/e2e

The test deletes what it uploads.
"""

import io
import os
import time
import uuid
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

BASE = os.environ.get("E2E_BASE_URL")
SAMPLES = Path(__file__).resolve().parents[3] / "sample_documents"
TIMEOUT_S = float(os.environ.get("E2E_TIMEOUT_S", "300"))
EXPECTED = {
    "annual-report.pdf": None,
    "scanned-delivery-note.pdf": "layout_ocr",
    "travel-policy.docx": "section",
    "project-kickoff.pptx": "slide",
    "department-budget.xlsx": "table_rows",
    "product-inventory.csv": "table_rows",
    "employee-handbook.md": "section",
    "meeting-notes.txt": "recursive_text",
}

pytestmark = [pytest.mark.e2e, pytest.mark.skipif(not BASE, reason="E2E_BASE_URL not set")]


@pytest.fixture
def http() -> Iterator[httpx.Client]:
    with httpx.Client(base_url=f"{BASE}/api/v1", timeout=60) as client:
        yield client


def sign_in(http: httpx.Client, email: str) -> dict[str, str]:
    resp = http.post(
        "/auth/login", json={"email": email, "password": os.environ["DEMO_USER_PASSWORD"]}
    )
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def unique_copy(path: Path) -> bytes:
    """Same content, other checksum: otherwise samples that were uploaded by hand before
    would be reported as duplicates."""
    mark = uuid.uuid4().hex
    data = path.read_bytes()
    if path.suffix in (".docx", ".pptx", ".xlsx"):
        buffer = io.BytesIO(data)
        with zipfile.ZipFile(buffer, "a") as archive:
            archive.comment = mark.encode()
        return buffer.getvalue()
    extra = {".pdf": f"\n%{mark}\n", ".csv": f"{mark[:8]},Test item,1,1\n"}
    return data + extra.get(path.suffix, f"\n\nRun {mark}.\n").encode()


def wait_until_done(http: httpx.Client, headers: dict[str, str], doc_id: str) -> dict[str, Any]:
    deadline = time.monotonic() + TIMEOUT_S
    while time.monotonic() < deadline:
        doc: dict[str, Any] = http.get(f"/documents/{doc_id}", headers=headers).json()
        if doc["status"] in ("completed", "failed", "cancelled"):
            return doc
        time.sleep(1)
    pytest.fail(f"still {doc['status']} after {TIMEOUT_S:.0f} s; is a worker running?")


def test_every_format_from_upload_to_indexed_and_back(http: httpx.Client) -> None:
    ready = http.get("/health/ready")
    assert ready.status_code == 200, ready.text
    acme, globex = (sign_in(http, f"admin@{t}.example") for t in ("acme", "globex"))

    files = [("files", (name, unique_copy(SAMPLES / name))) for name in EXPECTED]
    began = time.monotonic()
    results = http.post("/documents", headers=acme, files=files).json()["results"]
    assert time.monotonic() - began < 15  # the upload does not wait for processing
    created = {r["filename"]: r["document_id"] for r in results if r["outcome"] == "accepted"}
    try:
        assert created.keys() == EXPECTED.keys(), [(r["filename"], r["outcome"]) for r in results]
        for name, strategy in EXPECTED.items():
            doc = wait_until_done(http, acme, created[name])
            assert doc["status"] == "completed", (name, doc["error"])
            assert strategy is None or doc["chunking_strategy"] == strategy, name
            path = f"/documents/{created[name]}"
            chunks = http.get(f"{path}/chunks", headers=acme).json()
            assert chunks["total"] == doc["chunk_count"] > 0, name
            # Another tenant's administrator sees none of it.
            assert http.get(path, headers=globex).status_code == 404
            assert http.get(f"{path}/chunks", headers=globex).status_code == 404
            assert http.delete(path, headers=globex).status_code == 404
        again = http.post("/documents", headers=acme, files=files[:1]).json()["results"][0]
        assert again["outcome"] == "duplicate"
        metrics = http.get("/metrics", headers=acme).json()
        assert metrics["by_status"]["completed"] >= len(EXPECTED)
    finally:
        for doc_id in created.values():
            assert http.delete(f"/documents/{doc_id}", headers=acme).status_code == 204
    for doc_id in created.values():
        assert http.get(f"/documents/{doc_id}", headers=acme).status_code == 404


def test_invalid_files_are_rejected_at_upload(http: httpx.Client) -> None:
    headers = sign_in(http, "user@acme.example")
    for path, code in (
        ("invalid/not-really-a.pdf", "FORMAT_MISMATCH"),
        ("invalid/ragged-rows.csv", "CORRUPT_FILE"),
    ):
        data = (SAMPLES / path).read_bytes()
        files = [("files", (Path(path).name, data))]
        result = http.post("/documents", headers=headers, files=files).json()["results"][0]
        assert (result["outcome"], result["error"]["code"]) == ("rejected", code)
