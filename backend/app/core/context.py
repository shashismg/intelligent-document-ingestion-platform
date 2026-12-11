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


def bind_log_context(**values: Any) -> None:
    """Add identifiers to the current context without a scope of its own.

    Used by request dependencies (e.g. the authenticated tenant). The request middleware's
    ``log_context`` block resets the variable when the request ends, so values never leak
    into another request.
    """
    _check_keys(values)
    merged = get_log_context()
    merged.update({k: str(v) for k, v in values.items() if v is not None})
    _LOG_CONTEXT.set(merged)


def _check_keys(values: dict[str, Any]) -> None:
    unknown = set(values) - ALLOWED_CONTEXT_KEYS
    if unknown:
        raise ValueError(f"unsupported log context keys: {sorted(unknown)}")


@contextmanager
def log_context(**values: Any) -> Iterator[None]:
    """Bind correlation identifiers for the duration of a block.

    Unknown keys are rejected so that arbitrary (possibly sensitive) values cannot be
    smuggled into every log line.
    """
    _check_keys(values)
    merged = get_log_context()
    merged.update({k: str(v) for k, v in values.items() if v is not None})
    token = _LOG_CONTEXT.set(merged)
    try:
        yield
    finally:
        _LOG_CONTEXT.reset(token)
