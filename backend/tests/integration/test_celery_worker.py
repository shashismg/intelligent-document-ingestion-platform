"""A real Celery worker in its own process, over a filesystem broker (no Redis needed).

Set TEST_BROKER_URL to a Redis URL to run the same check against Redis.
"""

import os
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.base import Base
from app.models import Document, IngestionJob, Tenant, User
from app.services.ingestion.queue import CeleryJobQueue
from app.workers.celery_app import build_celery

BACKEND = Path(__file__).resolve().parents[2]


def test_worker_process_consumes_job(tmp_path: Path) -> None:
    broker = os.environ.get("TEST_BROKER_URL", "filesystem://")
    db_url = f"sqlite:///{tmp_path / 'db.sqlite'}"
    engine = create_engine(db_url)
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        tenant = Tenant(name="acme")
        s.add(tenant)
        s.flush()
        user = User(tenant_id=tenant.id, email="a@acme.example")
        s.add(user)
        s.flush()
        doc = Document(
            tenant_id=tenant.id,
            uploaded_by=user.id,
            original_filename="a.txt",
            storage_key="tenants/x/documents/y/original",
            detected_format="txt",
            file_size_bytes=1,
            checksum_sha256="0" * 64,
            status="queued",
        )
        s.add(doc)
        s.flush()
        job = IngestionJob(
            tenant_id=tenant.id, document_id=doc.id, status="queued", correlation_id="c1"
        )
        s.add(job)
        s.commit()
        job_id: uuid.UUID = job.id

    env = {
        **os.environ,
        "DATABASE_URL": db_url,
        "BROKER_URL": broker,
        "BROKER_FILESYSTEM_DIR": str(tmp_path / "broker"),
        "LOCAL_STORAGE_PATH": str(tmp_path / "objects"),
    }
    settings = Settings(
        broker_url=broker,  # type: ignore[arg-type]
        broker_filesystem_dir=str(tmp_path / "broker"),
    )
    CeleryJobQueue(build_celery(settings)).enqueue(job_id)
    log = (tmp_path / "worker.log").open("w")
    worker = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "celery",
            "-A",
            "app.workers.main",
            "worker",
            "-c",
            "1",
            "--without-gossip",
            "--without-mingle",
            "--without-heartbeat",
        ],
        cwd=BACKEND,
        env=env,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    try:
        row: Any = None
        for _ in range(60):
            with Session(engine) as s:
                row = s.get_one(IngestionJob, job_id)
                if row.status == "failed":
                    break
            time.sleep(0.5)
        # The object was never stored, so the real pipeline must fail at validation.
        assert row.error_code == "STORED_FILE_MISSING", (tmp_path / "worker.log").read_text()
        assert row.error_stage == "validating"
    finally:
        worker.terminate()
        try:
            worker.wait(20)
        except subprocess.TimeoutExpired:
            worker.kill()
        log.close()
