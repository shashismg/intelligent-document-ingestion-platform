import os
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

# Set before any app import: tests must never pick up a developer's .env or credentials.
os.environ["ENVIRONMENT"] = "test"
os.environ.setdefault("LOG_FORMAT", "json")
os.environ["JWT_SECRET_KEY"] = "test-only-signing-key-0123456789abcdefghijklmnop"

import app.models
import pytest
from app.core.config import Settings
from app.core.security import hash_password
from app.db.base import Base
from app.db.session import get_db_session
from app.main import create_app
from app.models import Tenant, User
from app.models.enums import UserRole
from app.services.ingestion.queue import QueueError
from app.services.storage import LocalFileStorage
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, event, make_url, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

TEST_PASSWORD = "correct-horse-battery-staple"


@pytest.fixture
def db_engine() -> Iterator[Engine]:
    """PostgreSQL when TEST_DATABASE_URL is set (must end in _test), else in-memory SQLite.

    The schema comes from the models here; migrations are checked separately.
    """
    url = os.environ.get("TEST_DATABASE_URL")
    if url:
        db_name = make_url(url).database or ""
        if not db_name.endswith("_test"):
            pytest.fail("TEST_DATABASE_URL must point to a database ending in '_test'")
        engine = create_engine(url)
        with engine.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
    else:
        engine = create_engine(
            "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
        )

        @event.listens_for(engine, "connect")
        def _fk_on(dbapi_conn: Any, _: Any) -> None:
            dbapi_conn.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def session_factory(db_engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=db_engine, expire_on_commit=False, autoflush=False)


@pytest.fixture
def db(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    with session_factory() as session:
        yield session


@pytest.fixture
def make_user(db: Session) -> Callable[..., User]:
    tenants: dict[str, Tenant] = {}

    def _make(
        tenant: str, email: str, role: UserRole = UserRole.TENANT_USER, **fields: Any
    ) -> User:
        if tenant not in tenants:
            tenants[tenant] = Tenant(name=tenant)
            db.add(tenants[tenant])
            db.flush()
        user = User(
            tenant_id=tenants[tenant].id,
            email=email,
            role=role.value,
            password_hash=hash_password(TEST_PASSWORD),
            **fields,
        )
        db.add(user)
        db.commit()
        return user

    return _make


@pytest.fixture
def storage(tmp_path: Path) -> LocalFileStorage:
    return LocalFileStorage(tmp_path / "objects")


class RecordingQueue:
    """In-memory JobQueue: records what was published."""

    def __init__(self) -> None:
        self.jobs: list[tuple[uuid.UUID, float]] = []
        self.broken = False

    def enqueue(self, job_id: uuid.UUID, *, delay_seconds: float = 0) -> None:
        if self.broken:
            raise QueueError("broker down")
        self.jobs.append((job_id, delay_seconds))

    def check(self) -> None:
        if self.broken:
            raise QueueError("broker down")

    def depth(self) -> int | None:
        return len(self.jobs)


@pytest.fixture
def queue() -> RecordingQueue:
    return RecordingQueue()


@pytest.fixture
def app_factory(
    session_factory: sessionmaker[Session], storage: LocalFileStorage, queue: RecordingQueue
) -> Callable[..., FastAPI]:
    """Build an app with settings overrides (e.g. small upload limits)."""

    def _build(**overrides: Any) -> FastAPI:
        application = create_app(
            Settings(**overrides), readiness_checks=[], storage=storage, queue=queue
        )

        def _session() -> Iterator[Session]:
            with session_factory() as session:
                yield session

        application.dependency_overrides[get_db_session] = _session
        return application

    return _build


@pytest.fixture
def app(app_factory: Callable[..., FastAPI]) -> FastAPI:
    return app_factory()


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def login(client: TestClient) -> Callable[[str], dict[str, str]]:
    def _login(email: str) -> dict[str, str]:
        resp = client.post("/api/v1/auth/login", json={"email": email, "password": TEST_PASSWORD})
        assert resp.status_code == 200, resp.text
        return {"Authorization": f"Bearer {resp.json()['access_token']}"}

    return _login


@pytest.fixture
def json_logs() -> Iterator[Callable[[], list[dict[str, Any]]]]:
    """Capture log records as parsed JSON lines (as the production formatter writes them)."""
    import io
    import json
    import logging

    from app.core.logging import JsonFormatter

    buffer = io.StringIO()
    handler = logging.StreamHandler(buffer)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.addHandler(handler)
    previous_level = root.level
    root.setLevel(logging.INFO)

    def read() -> list[dict[str, Any]]:
        return [json.loads(line) for line in buffer.getvalue().splitlines() if line]

    yield read
    root.removeHandler(handler)
    root.setLevel(previous_level)
