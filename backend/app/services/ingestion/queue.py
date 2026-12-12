"""Job queue interface. Only a job ID crosses the queue, never document content."""

import uuid
from typing import Any, Protocol

PROCESS_TASK = "ingestion.process_job"


class QueueError(Exception):
    """The job could not be handed to the queue."""


class JobQueue(Protocol):
    def enqueue(self, job_id: uuid.UUID, *, delay_seconds: float = 0) -> None: ...

    def check(self) -> None:
        """Readiness probe; raises on failure."""

    def depth(self) -> int | None:
        """Waiting messages, or None when the broker cannot tell."""

    def workers_online(self) -> int | None:
        """Workers that answer right now, or None when the broker cannot be asked."""


class CeleryJobQueue:
    """Publishes by task name, so the API never imports worker code."""

    def __init__(self, celery_app: Any) -> None:
        self.app = celery_app

    def enqueue(self, job_id: uuid.UUID, *, delay_seconds: float = 0) -> None:
        try:
            self.app.send_task(
                PROCESS_TASK,
                args=[str(job_id)],
                countdown=delay_seconds or None,
                retry=True,
                retry_policy={"max_retries": 2, "interval_start": 0.1, "interval_max": 0.5},
            )
        except Exception as exc:  # broker libraries raise many unrelated types
            raise QueueError("could not publish job") from exc

    def check(self) -> None:
        with self.app.connection_for_write(connect_timeout=2) as conn:
            conn.ensure_connection(max_retries=1, timeout=2)

    def depth(self) -> int | None:
        try:
            with self.app.connection_for_read(connect_timeout=2) as conn:
                conn.ensure_connection(max_retries=1, timeout=2)
                name = self.app.conf.task_default_queue
                return int(conn.default_channel.queue_declare(name, passive=True).message_count)
        except Exception:
            return None

    def workers_online(self) -> int | None:
        try:
            with self.app.connection_for_write(connect_timeout=2) as conn:
                conn.ensure_connection(max_retries=1, timeout=2)
                return len(self.app.control.ping(timeout=1, connection=conn))
        except Exception:
            return None
