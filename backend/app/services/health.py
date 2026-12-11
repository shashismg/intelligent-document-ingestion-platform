"""Readiness checks for external dependencies.

Each check returns only ok/failed. Reasons are logged server-side and never returned,
so the health endpoint leaks no hostnames, versions or credentials.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import text

from app.db.session import get_engine

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DependencyCheck:
    name: str
    probe: Callable[[], None]  # raises on failure


def check_database() -> None:
    with get_engine().connect() as conn:
        conn.execute(text("SELECT 1"))


def default_checks() -> list[DependencyCheck]:
    # Later milestones register redis, object storage and qdrant here.
    return [DependencyCheck("database", check_database)]


def run_checks(checks: list[DependencyCheck]) -> dict[str, str]:
    results: dict[str, str] = {}
    for check in checks:
        try:
            check.probe()
            results[check.name] = "ok"
        except Exception as exc:
            logger.warning(
                "readiness check failed",
                extra={"fields": {"dependency": check.name, "error_type": type(exc).__name__}},
            )
            results[check.name] = "failed"
    return results
