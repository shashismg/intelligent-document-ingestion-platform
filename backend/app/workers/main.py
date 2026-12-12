"""Worker entry point: thin Celery tasks around the pipeline runner.

celery -A app.workers.main worker --beat
"""

import uuid
from functools import lru_cache
from typing import Any

from celery.exceptions import SoftTimeLimitExceeded
from celery.signals import setup_logging

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import get_session_factory
from app.services.embeddings import build_embedding_provider
from app.services.ingestion.factory import build_stages
from app.services.ingestion.lifecycle import recover_stale_jobs
from app.services.ingestion.queue import PROCESS_TASK, CeleryJobQueue
from app.services.ingestion.runner import PipelineRunner
from app.services.storage import build_storage
from app.services.vector_store import build_vector_store
from app.workers.celery_app import build_celery

celery_app = build_celery(get_settings())


@setup_logging.connect  # type: ignore[untyped-decorator]
def _setup_logging(**_: Any) -> None:
    configure_logging(get_settings())


@lru_cache
def get_runner() -> PipelineRunner:
    """Built once per worker process, on first use, so models are loaded after the fork."""
    settings = get_settings()
    return PipelineRunner(
        get_session_factory(),
        CeleryJobQueue(celery_app),
        settings,
        build_stages(
            settings,
            build_storage(settings),
            build_embedding_provider(settings),
            build_vector_store(settings),
        ),
        timeout_exceptions=(SoftTimeLimitExceeded,),
    )


@celery_app.task(name=PROCESS_TASK, bind=True)  # type: ignore[untyped-decorator]
def process_job(self: Any, job_id: str) -> str:
    info = self.request.delivery_info or {}
    return get_runner().run(uuid.UUID(job_id), redelivered=bool(info.get("redelivered"))).value


@celery_app.task(name="ingestion.recover_stale_jobs")  # type: ignore[untyped-decorator]
def recover_stale() -> int:
    with get_session_factory()() as session:
        return recover_stale_jobs(session, CeleryJobQueue(celery_app), get_settings())


celery_app.conf.beat_schedule = {
    "recover-stale-jobs": {
        "task": "ingestion.recover_stale_jobs",
        "schedule": float(get_settings().recovery_interval_s),
    }
}
