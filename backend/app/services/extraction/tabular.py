"""Shared rules for spreadsheet and CSV rows."""

from collections.abc import Sequence
from datetime import date, datetime, time
from typing import Any


def cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() and abs(value) < 1e15 else repr(value)
    if isinstance(value, datetime):
        return value.date().isoformat() if value.time() == time() else value.isoformat(" ")
    if isinstance(value, (date, time)):
        return value.isoformat()
    return " ".join(str(value).split())


def _numeric(text: str) -> bool:
    try:
        float(text.replace(",", "").replace("%", ""))
        return True
    except ValueError:
        return False


def looks_like_header(first: Sequence[str], rest: Sequence[Sequence[str]]) -> bool:
    """A header is a first row of distinct, non-empty, non-numeric labels with data below."""
    return (
        bool(rest)
        and all(cell.strip() for cell in first)
        and not any(_numeric(cell) for cell in first)
        and len({cell.strip().lower() for cell in first}) == len(first)
    )


def row_text(columns: Sequence[str], row: Sequence[str]) -> str:
    """One self-describing line per row: each value keeps its column name."""
    if columns:
        return " | ".join(f"{c}: {v}" for c, v in zip(columns, row, strict=True) if v)
    return " | ".join(v for v in row if v)


def table_text(columns: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    return "\n".join(line for row in rows if (line := row_text(columns, row)))
