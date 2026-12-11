import json
import uuid
from collections.abc import Callable
from typing import Any

import pytest
from app.api.deps import require_roles
from app.models import Tenant, User
from app.models.enums import TenantStatus, UserRole, UserStatus
from app.services.auth.principal import Principal
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.conftest import TEST_PASSWORD

LoginFn = Callable[[str], dict[str, str]]
MakeUser = Callable[..., User]
ReadLogs = Callable[[], list[dict[str, Any]]]


def test_login_and_me(client: TestClient, make_user: MakeUser, login: LoginFn) -> None:
    user = make_user("acme", "alice@acme.example", UserRole.TENANT_ADMIN)
    resp = client.get("/api/v1/auth/me", headers=login("alice@acme.example"))
    assert resp.status_code == 200
    body = resp.json()
    assert body["user_id"] == str(user.id)
    assert body["tenant_id"] == str(user.tenant_id)
    assert body["tenant_name"] == "acme"
    assert body["role"] == "tenant_admin"


def test_login_email_is_case_insensitive(client: TestClient, make_user: MakeUser) -> None:
    make_user("acme", "alice@acme.example")
    resp = client.post(
        "/api/v1/auth/login", json={"email": "  Alice@ACME.example ", "password": TEST_PASSWORD}
    )
    assert resp.status_code == 200
    assert resp.json()["token_type"] == "bearer"


@pytest.mark.parametrize(
    "email,password",
    [
        ("alice@acme.example", "wrong-password-123"),
        ("nobody@acme.example", TEST_PASSWORD),
    ],
)
def test_login_failures_are_indistinguishable(
    client: TestClient, make_user: MakeUser, email: str, password: str
) -> None:
    make_user("acme", "alice@acme.example")
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "INVALID_CREDENTIALS"
    assert resp.json()["error"]["message"] == "Invalid email or password."


def test_disabled_user_cannot_login(client: TestClient, make_user: MakeUser) -> None:
    make_user("acme", "alice@acme.example", status=UserStatus.DISABLED.value)
    resp = client.post(
        "/api/v1/auth/login", json={"email": "alice@acme.example", "password": TEST_PASSWORD}
    )
    assert resp.status_code == 401


def test_suspended_tenant_cannot_login(
    client: TestClient, make_user: MakeUser, db: Session
) -> None:
    user = make_user("acme", "alice@acme.example")
    tenant = db.get(Tenant, user.tenant_id)
    assert tenant is not None
    tenant.status = TenantStatus.SUSPENDED.value
    db.commit()
    resp = client.post(
        "/api/v1/auth/login", json={"email": "alice@acme.example", "password": TEST_PASSWORD}
    )
    assert resp.status_code == 401


def test_token_rejected_after_user_disabled(
    client: TestClient, make_user: MakeUser, login: LoginFn, db: Session
) -> None:
    user = make_user("acme", "alice@acme.example")
    headers = login("alice@acme.example")
    user.status = UserStatus.DISABLED.value
    db.commit()
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 401


def test_token_for_deleted_user_rejected(
    client: TestClient, make_user: MakeUser, login: LoginFn, db: Session
) -> None:
    user = make_user("acme", "alice@acme.example")
    headers = login("alice@acme.example")
    db.delete(user)
    db.commit()
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 401


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer"},
        {"Authorization": "Bearer not-a-jwt"},
        {"Authorization": "Basic dXNlcjpwYXNz"},
    ],
)
def test_unauthenticated_requests_rejected(client: TestClient, headers: dict[str, str]) -> None:
    resp = client.get("/api/v1/auth/me", headers=headers)
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "UNAUTHENTICATED"


def test_client_supplied_tenant_is_ignored(
    client: TestClient, make_user: MakeUser, login: LoginFn
) -> None:
    alice = make_user("acme", "alice@acme.example")
    bob = make_user("globex", "bob@globex.example")
    resp = client.get(
        f"/api/v1/auth/me?tenant_id={bob.tenant_id}",
        headers={**login("alice@acme.example"), "X-Tenant-ID": str(bob.tenant_id)},
    )
    assert resp.status_code == 200
    assert resp.json()["tenant_id"] == str(alice.tenant_id)


def test_tenant_and_user_bound_to_logs(
    client: TestClient, make_user: MakeUser, login: LoginFn, json_logs: ReadLogs
) -> None:
    alice = make_user("acme", "alice@acme.example")
    client.get("/api/v1/auth/me", headers=login("alice@acme.example"))
    access = [x for x in json_logs() if x["logger"] == "app.access"]
    login_line, me_line = access[-2], access[-1]
    assert "tenant_id" not in login_line  # unauthenticated request: no tenant bound
    assert me_line["tenant_id"] == str(alice.tenant_id)
    assert me_line["user_id"] == str(alice.id)


def test_failed_login_does_not_log_email_or_password(
    client: TestClient, make_user: MakeUser, json_logs: ReadLogs
) -> None:
    make_user("acme", "alice@acme.example")
    client.post(
        "/api/v1/auth/login", json={"email": "alice@acme.example", "password": "wrong-password-123"}
    )
    out = json.dumps(json_logs())
    assert "login failed" in out
    assert "alice@acme.example" not in out
    assert "wrong-password-123" not in out


def test_require_roles(
    app: FastAPI, client: TestClient, make_user: MakeUser, login: LoginFn
) -> None:
    @app.get("/_test/admin-only")
    def admin_only(
        p: Principal = Depends(require_roles(UserRole.TENANT_ADMIN, UserRole.PLATFORM_ADMIN)),
    ) -> dict[str, str]:
        return {"user": str(p.user_id)}

    make_user("acme", "admin@acme.example", UserRole.TENANT_ADMIN)
    make_user("acme", "user@acme.example", UserRole.TENANT_USER)
    assert client.get("/_test/admin-only", headers=login("admin@acme.example")).status_code == 200
    resp = client.get("/_test/admin-only", headers=login("user@acme.example"))
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "FORBIDDEN"
    assert client.get("/_test/admin-only").status_code == 401


def test_random_uuid_subject_is_rejected(client: TestClient) -> None:
    from app.core.config import Settings
    from app.core.security import create_access_token

    token = create_access_token(uuid.uuid4(), Settings()).token
    resp = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 401
