"""Consistent UTC ISO-8601 date and timestamp helpers."""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Optional


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def utc_now_iso() -> str:
    """UTC timestamp string stored consistently in Excel cells."""
    return utc_now().strftime("%Y-%m-%d %H:%M:%S")


def today_iso() -> str:
    return utc_now().strftime("%Y-%m-%d")


def parse_date(value: Any) -> Optional[date]:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y/%m/%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(text[:19] if len(text) > 19 and "T" in text else text, fmt).date()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        return None


def parse_datetime_str(value: Any) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, date):
        return value.strftime("%Y-%m-%d")
    return str(value).strip()


def format_date_str(value: Any) -> str:
    d = parse_date(value)
    return d.strftime("%Y-%m-%d") if d else (str(value).strip() if value else "")


def is_overdue(due_date_value: Any, status: str) -> bool:
    if (status or "").strip() == "Completed":
        return False
    due = parse_date(due_date_value)
    if due is None:
        return False
    return due < utc_now().date()
