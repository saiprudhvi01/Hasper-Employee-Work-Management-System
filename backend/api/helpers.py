"""Shared API serializers, RBAC scoping helpers, and error translation."""

from __future__ import annotations

from typing import Any, Dict, List, Set

from fastapi import HTTPException, status

from backend.auth.deps import CurrentUser
from backend.drive.client import DriveAPIError, DriveAuthError, DriveQuotaError
from backend.storage.engine import DriveExcelStorage
from backend.utils.datetime_utils import is_overdue
from backend.utils.validation import display_cell_text


def ensure_storage_ready(storage: DriveExcelStorage) -> None:
    if not storage.is_connected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google Drive is not connected yet. Complete Google OAuth setup at /setup.html.",
        )
    if not storage.is_initialized:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google Drive folders and Excel workbooks are not initialized yet. Complete setup at /setup.html.",
        )


def handle_storage_error(exc: Exception) -> HTTPException:
    if isinstance(exc, DriveAuthError):
        return HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))
    if isinstance(exc, DriveQuotaError):
        return HTTPException(status_code=status.HTTP_507_INSUFFICIENT_STORAGE, detail=str(exc))
    if isinstance(exc, ValueError):
        return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    if isinstance(exc, DriveAPIError):
        return HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))
    return HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc))


def build_employee_name_map(employees: List[Dict[str, Any]]) -> Dict[str, str]:
    return {
        str(e.get("Employee ID", "")).strip(): display_cell_text(str(e.get("Full Name", "")))
        for e in employees
        if e.get("Employee ID")
    }


def serialize_employee(row: Dict[str, Any], name_map: Dict[str, str] | None = None, user_row: Dict[str, Any] | None = None) -> Dict[str, Any]:
    mgr_id = str(row.get("Manager ID", "")).strip()
    out: Dict[str, Any] = {
        "employee_id": str(row.get("Employee ID", "")).strip(),
        "full_name": display_cell_text(str(row.get("Full Name", ""))),
        "email": str(row.get("Email", "")).strip(),
        "phone": display_cell_text(str(row.get("Phone", ""))),
        "department": display_cell_text(str(row.get("Department", ""))),
        "designation": display_cell_text(str(row.get("Designation", ""))),
        "manager_id": mgr_id,
        "manager_name": (name_map or {}).get(mgr_id, "") if mgr_id else "",
        "joining_date": str(row.get("Joining Date", "")).strip()[:10],
        "account_status": str(row.get("Account Status", "")).strip(),
        "created_date": str(row.get("Created Date", "")).strip(),
    }
    if user_row:
        out["has_account"] = True
        out["user_id"] = str(user_row.get("User ID", "")).strip()
        out["username"] = str(user_row.get("Username", "")).strip()
        out["role"] = str(user_row.get("Role", "")).strip().lower()
        out["last_login"] = str(user_row.get("Last Login", "")).strip()
    else:
        out["has_account"] = False
    return out


def serialize_user(row: Dict[str, Any], name_map: Dict[str, str] | None = None) -> Dict[str, Any]:
    eid = str(row.get("Employee ID", "")).strip()
    return {
        "user_id": str(row.get("User ID", "")).strip(),
        "employee_id": eid,
        "full_name": (name_map or {}).get(eid, ""),
        "username": str(row.get("Username", "")).strip(),
        "role": str(row.get("Role", "")).strip().lower(),
        "account_status": str(row.get("Account Status", "")).strip(),
        "created_date": str(row.get("Created Date", "")).strip(),
        "last_login": str(row.get("Last Login", "")).strip(),
    }


def serialize_task(row: Dict[str, Any], name_map: Dict[str, str] | None = None) -> Dict[str, Any]:
    emp_id = str(row.get("Assigned Employee ID", "")).strip()
    mgr_id = str(row.get("Assigned Manager ID", "")).strip()
    st = str(row.get("Status", "")).strip()
    due = str(row.get("Due Date", "")).strip()[:10]
    pct_raw = row.get("Completion Percentage", 0)
    try:
        pct = int(float(pct_raw)) if pct_raw != "" else 0
    except (TypeError, ValueError):
        pct = 0
    out: Dict[str, Any] = {
        "task_id": str(row.get("Task ID", "")).strip(),
        "task_title": display_cell_text(str(row.get("Task Title", ""))),
        "description": display_cell_text(str(row.get("Description", ""))),
        "assigned_employee_id": emp_id,
        "assigned_employee_name": (name_map or {}).get(emp_id, emp_id),
        "assigned_manager_id": mgr_id,
        "assigned_manager_name": (name_map or {}).get(mgr_id, mgr_id),
        "priority": str(row.get("Priority", "")).strip(),
        "start_date": str(row.get("Start Date", "")).strip()[:10],
        "due_date": due,
        "status": st,
        "completion_percentage": pct,
        "is_overdue": is_overdue(due, st),
        "created_date": str(row.get("Created Date", "")).strip(),
        "updated_date": str(row.get("Updated Date", "")).strip(),
        "employee_comments": display_cell_text(str(row.get("Employee Comments", ""))),
        "manager_comments": display_cell_text(str(row.get("Manager Comments", ""))),
    }
    if "_workbook_id" in row:
        out["workbook_id"] = row["_workbook_id"]
        out["workbook_status"] = row.get("_workbook_status", "ACTIVE")
    return out


def serialize_task_update(row: Dict[str, Any], name_map: Dict[str, str] | None = None) -> Dict[str, Any]:
    eid = str(row.get("Employee ID", "")).strip()
    pct_raw = row.get("Completion Percentage", 0)
    try:
        pct = int(float(pct_raw)) if pct_raw != "" else 0
    except (TypeError, ValueError):
        pct = 0
    return {
        "update_id": str(row.get("Update ID", "")).strip(),
        "task_id": str(row.get("Task ID", "")).strip(),
        "employee_id": eid,
        "author_name": (name_map or {}).get(eid, eid),
        "author_role": str(row.get("Author Role", "")).strip(),
        "previous_status": str(row.get("Previous Status", "")).strip(),
        "new_status": str(row.get("New Status", "")).strip(),
        "completion_percentage": pct,
        "comment": display_cell_text(str(row.get("Comment", ""))),
        "updated_date": str(row.get("Updated Date", "")).strip(),
    }


def get_manager_team_ids(manager_employee_id: str, employees: List[Dict[str, Any]]) -> Set[str]:
    return {
        str(e.get("Employee ID", "")).strip()
        for e in employees
        if str(e.get("Manager ID", "")).strip() == manager_employee_id
    }


def can_access_task(user: CurrentUser, task: Dict[str, Any], team_ids: Set[str]) -> bool:
    # Admin and MD (Managing Director) can inspect every task across Hasper
    if user.role in ("admin", "md"):
        return True
    assigned_emp = str(task.get("Assigned Employee ID", "")).strip()
    assigned_mgr = str(task.get("Assigned Manager ID", "")).strip()
    if user.role == "manager":
        # Managers can access tasks they assigned or tasks of employees under Hasper they coordinate
        return assigned_mgr == user.employee_id or assigned_emp in team_ids
    return assigned_emp == user.employee_id
