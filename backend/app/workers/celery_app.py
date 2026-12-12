"""Celery application. Start a worker with: celery -A app.workers.main worker"""

from pathlib import Path
from typing import Any

from celery import Celery

from app.core.config import Settings


def _transport_options(settings: Settings, broker_url: str) -> dict[str, Any]:
    if broker_url.startswith("filesystem://"):  # tests: a broker without a server
        root = Path(settings.broker_filesystem_dir)
        folders = {
            "data_folder_in": root / "queue",
            "data_folder_out": root / "queue",
            "control_folder": root / "control",
        }
        for folder in folders.values():
            folder.mkdir(parents=True, exist_ok=True)
        return {name: str(folder) for name, folder in folders.items()}
    return {
        # Must exceed the longest task, or Redis would redeliver running jobs.
        "visibility_timeout": settings.task_hard_time_limit_s * 4,
        "socket_connect_timeout": 3,
    }


def build_celery(settings: Settings) -> Celery:
    broker_url = settings.broker_url.get_secret_value()
    app = Celery("ingestion", broker=broker_url)
    app.conf.update(
        task_default_queue="ingestion",
        task_ignore_result=True,  # job state lives in PostgreSQL
        task_serializer="json",
        accept_content=["json"],
        # Acknowledge after the run, so a killed worker's job is delivered again.
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        worker_prefetch_multiplier=1,
        task_soft_time_limit=settings.task_soft_time_limit_s,
        task_time_limit=settings.task_hard_time_limit_s,
        worker_max_tasks_per_child=settings.worker_max_tasks_per_child,
        worker_max_memory_per_child=settings.worker_max_memory_per_child_kb,
        broker_connection_retry_on_startup=True,
        broker_transport_options=_transport_options(settings, broker_url),
        worker_hijack_root_logger=False,
        timezone="UTC",
    )
    return app
