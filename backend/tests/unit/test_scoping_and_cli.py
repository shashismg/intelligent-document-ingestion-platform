import uuid
from collections.abc import Callable
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app import cli
from app.db.scoping import UnscopedModelError, scope_to_tenant
from app.models import Tenant, User
from app.models.enums import UserRole

MakeUser = Callable[..., User]


def test_scope_to_tenant_filters_rows(db: Session, make_user: MakeUser) -> None:
    alice = make_user("acme", "alice@acme.example")
    make_user("globex", "bob@globex.example")
    rows = db.scalars(scope_to_tenant(select(User), User, alice.tenant_id)).all()
    assert [u.email for u in rows] == ["alice@acme.example"]


def test_scope_rejects_unscoped_model() -> None:
    with pytest.raises(UnscopedModelError):
        scope_to_tenant(select(Tenant), Tenant, uuid.uuid4())


def test_scope_rejects_string_tenant_id() -> None:
    with pytest.raises(TypeError):
        scope_to_tenant(select(User), User, "6f1c...")  # type: ignore[arg-type]


def test_seed_demo_is_idempotent(
    session_factory: sessionmaker[Session],
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(cli, "get_session_factory", lambda: session_factory)
    monkeypatch.setenv("DEMO_USER_PASSWORD", "demo-password-for-tests")
    assert cli.main(["seed-demo"]) == 0
    assert cli.main(["seed-demo"]) == 0
    out = capsys.readouterr().out
    assert out.count("created") == 4 and out.count("exists") == 4
    assert "demo-password-for-tests" not in out
    users = db.scalars(select(User)).all()
    assert len(users) == 4
    tenants = {t.id: t.name for t in db.scalars(select(Tenant))}
    assert {tenants[u.tenant_id] for u in users} == {"acme", "globex"}
    assert {u.role for u in users} == {UserRole.TENANT_ADMIN.value, UserRole.TENANT_USER.value}


def test_seed_demo_rejects_short_password(
    session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "get_session_factory", lambda: session_factory)
    monkeypatch.setenv("DEMO_USER_PASSWORD", "short")
    with pytest.raises(SystemExit, match="at least"):
        cli.main(["seed-demo"])


def test_create_user_refuses_email_in_other_tenant(
    session_factory: sessionmaker[Session],
    make_user: MakeUser,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    make_user("acme", "alice@acme.example")
    monkeypatch.setattr(cli, "get_session_factory", lambda: session_factory)
    monkeypatch.setenv("USER_PASSWORD", "another-long-password")
    with pytest.raises(SystemExit, match="another tenant"):
        cli.main(["create-user", "--tenant", "globex", "--email", "ALICE@acme.example"])


def test_init_storage_local(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from app.core.config import get_settings

    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("LOCAL_STORAGE_PATH", str(tmp_path / "objects"))
    get_settings.cache_clear()
    try:
        assert cli.main(["init-storage"]) == 0
    finally:
        get_settings.cache_clear()
    assert (tmp_path / "objects").is_dir()
    assert "ready" in capsys.readouterr().out
