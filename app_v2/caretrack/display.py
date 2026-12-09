"""Turn database values into JSON-safe values and display strings."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

EMPTY = "—"


def jsonable(value):
    """A JSON value that matches audit.json (which was written with json's default=str)."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode("utf-8", errors="replace")
    if isinstance(value, datetime):
        return str(value)
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def cell_text(value) -> str:
    return EMPTY if value is None else str(jsonable(value))


def plain_decimal(value) -> str:
    """120.0000 -> '120', 72.50 -> '72.5' (never an exponent)."""
    return format(Decimal(str(value)).normalize(), "f")


def fmt_int(n) -> str:
    return f"{int(n):,}"


def fmt_date(d) -> str:
    """Dec 11, 2025"""
    return f"{d:%b} {d.day}, {d.year}"


def plural(n: int, one: str, many: str | None = None) -> str:
    return f"{fmt_int(n)} {one if n == 1 else (many or one + 's')}"


def receipt(row_count: int, fetched_at_utc: datetime, elapsed_ms: float) -> str:
    return (f"Fetched {plural(row_count, 'row')} live from MySQL at {fetched_at_utc:%H:%M:%S} UTC "
            f"in {elapsed_ms:.0f} ms.")


def _is_number(value) -> bool:
    return isinstance(value, (int, float, Decimal)) and not isinstance(value, bool)


def table_json(columns: list, rows: list, labels: dict) -> dict:
    """Columns (name, readable label, numeric flag) and display strings for every cell."""
    numeric = [bool(rows) and all(r[i] is None or _is_number(r[i]) for r in rows)
               and any(r[i] is not None for r in rows) for i in range(len(columns))]
    return {"columns": [{"name": c, "label": labels.get(c, c), "numeric": numeric[i]}
                        for i, c in enumerate(columns)],
            "cells": [[cell_text(v) for v in row] for row in rows]}
