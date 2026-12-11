"""Request/job correlation context carried through logs via contextvars.

Only identifiers are stored here — never document content or credentials.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

_LOG_CONTEXT: ContextVar[dict[str, str] | None] = ContextVar("log_context", default=None)

ALLOWED_CONTEXT_KEYS = frozenset(
    {"request_id", "correlation_id", "tenant_id", "user_id", "document_id", "job_id", "stage"}
)


def get_log_context() -> dict[str, str]:
    return dict(_LOG_CONTEXT.get() or {})


@contextmanager
def log_context(**values: Any) -> Iterator[None]:
    """Bind correlation identifiers for the duration of a block.

    Unknown keys are rejected so that arbitrary (possibly sensitive) values cannot be
    smuggled into every log line.
    """
    unknown = set(values) - ALLOWED_CONTEXT_KEYS
    if unknown:
        raise ValueError(f"unsupported log context keys: {sorted(unknown)}")
    merged = get_log_context()
    merged.update({k: str(v) for k, v in values.items() if v is not None})
    token = _LOG_CONTEXT.set(merged)
    try:
        yield
    finally:
        _LOG_CONTEXT.reset(token)
