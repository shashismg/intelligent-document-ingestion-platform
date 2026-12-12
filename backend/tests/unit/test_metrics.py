"""Metrics endpoint: figures, role scoping, and no content for the platform role."""

from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.models import User
from app.models.enums import UserRole
from app.services.ingestion.runner import RunOutcome
from app.services.metrics import percentile
from tests.conftest import RecordingQueue

Headers = dict[str, str]


def send(client: TestClient, headers: Headers, name: str, data: bytes) -> None:
    resp = client.post("/api/v1/documents", headers=headers, files=[("files", (name, data))])
    assert resp.json()["results"][0]["outcome"] == "accepted"


def test_metrics_by_role(
    client: TestClient, make_user: Callable[..., User], login: Callable[[str], Headers],
    process: Callable[[], list[RunOutcome]], queue: RecordingQueue,
) -> None:  # fmt: skip
    make_user("acme", "admin@acme.example", UserRole.TENANT_ADMIN)
    make_user("acme", "user@acme.example")
    make_user("globex", "admin@globex.example", UserRole.TENANT_ADMIN)
    make_user("ops", "root@ops.example", UserRole.PLATFORM_ADMIN)
    acme, globex, root = (
        login(x) for x in ("admin@acme.example", "admin@globex.example", "root@ops.example")
    )
    send(client, acme, "secret-a.txt", b"Alpha text. Beta text.")
    send(client, acme, "blank.md", b"---\n\n***\n")  # no text: fails permanently
    send(client, globex, "secret-g.csv", b"a,b\n1,2\n3,4\n")
    process()
    send(client, globex, "waiting.txt", b"Still queued.")

    def get(headers: Headers, query: str = "") -> dict[str, Any]:
        resp = client.get(f"/api/v1/metrics{query}", headers=headers)
        assert resp.status_code == 200, resp.text
        assert "secret" not in resp.text
        body: dict[str, Any] = resp.json()
        return body

    ours = get(acme)
    assert ours["scope"] == "tenant" and ours["platform"] is None
    assert ours["by_status"] == {"completed": 1, "failed": 1}
    assert ours["failure_rate"] == 0.5 and ours["completed_last_hour"] == 1
    assert ours["failures_by_code"] == {"NO_EXTRACTABLE_TEXT": 1}
    assert ours["recent_failures"][0]["stage"] == "extracting"
    assert ours["avg_chunks_per_document"] == 1
    latency = {(x["stage"], x["format"]): x for x in ours["stage_latency"]}
    assert latency[("extracting", "txt")]["runs"] == 1
    assert not any(fmt == "csv" for _, fmt in latency)

    theirs = get(globex)
    assert theirs["by_status"] == {"completed": 1, "queued": 1}
    assert theirs["failures_by_code"] == {} and theirs["failure_rate"] == 0

    everything = get(root, "?days=1")
    assert everything["scope"] == "platform" and everything["documents"] == 4
    assert everything["platform"] == {"queue_depth": 1, "workers_online": 1}
    queue.broken = True
    assert get(root)["platform"]["workers_online"] is None

    assert client.get("/api/v1/metrics", headers=login("user@acme.example")).status_code == 403
    assert client.get("/api/v1/metrics").status_code == 401
    assert client.get("/api/v1/metrics?days=0", headers=acme).status_code == 422


@pytest.mark.parametrize("share,expected", [(0.5, 2), (0.95, 4), (0.01, 1), (1, 4)])
def test_percentile(share: float, expected: int) -> None:
    assert percentile([1, 2, 3, 4], share) == expected
