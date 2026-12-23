"""Domain constants and input validation helpers."""

from __future__ import annotations

import re

ROLES = ("admin", "md", "manager", "employee")
ACCOUNT_STATUSES = ("Active", "Inactive")
TASK_PRIORITIES = ("Low", "Medium", "High", "Critical")
TASK_STATUSES = ("Not Started", "In Progress", "On Hold", "Completed")

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_USERNAME_RE = re.compile(r"^[a-zA-Z0-9._-]{3,40}$")


def validate_email(email: str) -> str:
    value = (email or "").strip().lower()
    if not value or not _EMAIL_RE.match(value):
        raise ValueError("Please provide a valid email address.")
    return value


def validate_username(username: str) -> str:
    value = (username or "").strip().lower()
    if not _USERNAME_RE.match(value):
        raise ValueError("Username must be 3-40 characters (letters, numbers, ., _, -).")
    return value


def validate_password(password: str, min_length: int = 8) -> str:
    if not password or len(password) < min_length:
        raise ValueError(f"Password must be at least {min_length} characters long.")
    if len(password) > 128:
        raise ValueError("Password must be 128 characters or fewer.")
    return password


def validate_role(role: str) -> str:
    value = (role or "").strip().lower()
    if value not in ROLES:
        raise ValueError(f"Role must be one of: {', '.join(ROLES)}.")
    return value


def validate_priority(priority: str) -> str:
    value = (priority or "").strip()
    mapping = {p.lower(): p for p in TASK_PRIORITIES}
    if value.lower() not in mapping:
        raise ValueError(f"Priority must be one of: {', '.join(TASK_PRIORITIES)}.")
    return mapping[value.lower()]


def validate_task_status(status: str) -> str:
    value = (status or "").strip()
    mapping = {s.lower(): s for s in TASK_STATUSES}
    if value.lower() not in mapping:
        raise ValueError(f"Status must be one of: {', '.join(TASK_STATUSES)}.")
    return mapping[value.lower()]


def validate_percentage(value: int | float) -> int:
    try:
        pct = int(round(float(value)))
    except (TypeError, ValueError) as exc:
        raise ValueError("Completion percentage must be a number between 0 and 100.") from exc
    if pct < 0 or pct > 100:
        raise ValueError("Completion percentage must be between 0 and 100.")
    return pct


def sanitize_cell_text(value: str | None, max_len: int = 2000) -> str:
    """Prevent Excel formula injection when strings are written to .xlsx cells."""
    if value is None:
        return ""
    text = str(value).strip()
    if len(text) > max_len:
        text = text[:max_len]
    # Prefix potentially dangerous leading formula characters with a single quote
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        # Allow pure negative/positive numbers only if desired; here we keep safe text
        if not re.match(r"^-?\d+(\.\d+)?$", text):
            return "'" + text
    return text


def display_cell_text(value: str | None) -> str:
    """Strip our formula-injection guard quote when returning text via JSON API."""
    if value is None:
        return ""
    text = str(value)
    if len(text) >= 2 and text[0] == "'" and text[1] in ("=", "+", "-", "@", "\t", "\r"):
        return text[1:]
    return text
