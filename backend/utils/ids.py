"""Unique ID generators for all Excel records."""

from __future__ import annotations

import uuid


def new_id(prefix: str, length: int = 8) -> str:
    """Generate a compact uppercase unique identifier, e.g. EMP-A1B2C3D4."""
    return f"{prefix}-{uuid.uuid4().hex[:length].upper()}"


def new_employee_id() -> str:
    return new_id("EMP", 8)


def new_user_id() -> str:
    return new_id("USR", 8)


def new_task_id() -> str:
    return new_id("TSK", 8)


def new_update_id() -> str:
    return new_id("UPD", 10)


def new_activity_id() -> str:
    return new_id("ACT", 10)


def new_operation_id() -> str:
    return new_id("OP", 12)
