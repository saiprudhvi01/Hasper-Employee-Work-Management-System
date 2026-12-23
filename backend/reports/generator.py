"""Generate downloadable .xlsx report workbooks from Google Drive Excel data."""

from __future__ import annotations

from typing import Any, Dict, List, Tuple

from backend.storage.excel_io import build_report_workbook_bytes
from backend.utils.datetime_utils import is_overdue
from backend.utils.validation import display_cell_text


def build_employees_report(employees: List[Dict[str, Any]], users: List[Dict[str, Any]]) -> bytes:
    name_map = {str(e.get("Employee ID", "")): display_cell_text(str(e.get("Full Name", ""))) for e in employees}
    user_by_emp = {str(u.get("Employee ID", "")): u for u in users}
    headers = [
        "Employee ID",
        "Full Name",
        "Email",
        "Phone",
        "Department",
        "Designation",
        "Manager",
        "Role",
        "Username",
        "Joining Date",
        "Account Status",
        "Last Login",
    ]
    rows: List[List[Any]] = []
    for e in employees:
        eid = str(e.get("Employee ID", ""))
        u = user_by_emp.get(eid, {})
        mid = str(e.get("Manager ID", ""))
        rows.append(
            [
                eid,
                display_cell_text(str(e.get("Full Name", ""))),
                str(e.get("Email", "")),
                display_cell_text(str(e.get("Phone", ""))),
                display_cell_text(str(e.get("Department", ""))),
                display_cell_text(str(e.get("Designation", ""))),
                name_map.get(mid, mid) if mid else "",
                str(u.get("Role", "")),
                str(u.get("Username", "")),
                str(e.get("Joining Date", ""))[:10],
                str(e.get("Account Status", "")),
                str(u.get("Last Login", "")),
            ]
        )
    return build_report_workbook_bytes({"Employees": (headers, rows)})


def build_tasks_report(
    title: str,
    tasks: List[Dict[str, Any]],
    employees: List[Dict[str, Any]],
    updates: List[Dict[str, Any]] | None = None,
) -> bytes:
    name_map = {str(e.get("Employee ID", "")): display_cell_text(str(e.get("Full Name", ""))) for e in employees}
    t_headers = [
        "Task ID",
        "Task Title",
        "Description",
        "Assigned Employee",
        "Assigned Manager",
        "Priority",
        "Start Date",
        "Due Date",
        "Status",
        "Completion %",
        "Overdue",
        "Employee Comments",
        "Manager Comments",
        "Created Date",
        "Updated Date",
        "Workbook",
    ]
    t_rows: List[List[Any]] = []
    for t in tasks:
        eid = str(t.get("Assigned Employee ID", ""))
        mid = str(t.get("Assigned Manager ID", ""))
        st = str(t.get("Status", ""))
        due = str(t.get("Due Date", ""))[:10]
        t_rows.append(
            [
                str(t.get("Task ID", "")),
                display_cell_text(str(t.get("Task Title", ""))),
                display_cell_text(str(t.get("Description", ""))),
                name_map.get(eid, eid),
                name_map.get(mid, mid),
                str(t.get("Priority", "")),
                str(t.get("Start Date", ""))[:10],
                due,
                st,
                int(float(t.get("Completion Percentage") or 0)),
                "Yes" if is_overdue(due, st) else "No",
                display_cell_text(str(t.get("Employee Comments", ""))),
                display_cell_text(str(t.get("Manager Comments", ""))),
                str(t.get("Created Date", "")),
                str(t.get("Updated Date", "")),
                str(t.get("_workbook_id", "ACTIVE")),
            ]
        )

    sheets: Dict[str, Tuple[List[str], List[List[Any]]]] = {title[:31]: (t_headers, t_rows)}
    if updates is not None:
        task_ids = {str(t.get("Task ID", "")) for t in tasks}
        u_headers = ["Update ID", "Task ID", "Updated By", "Role", "Previous Status", "New Status", "Completion %", "Comment", "Updated Date"]
        u_rows = [
            [
                str(u.get("Update ID", "")),
                str(u.get("Task ID", "")),
                name_map.get(str(u.get("Employee ID", "")), str(u.get("Employee ID", ""))),
                str(u.get("Author Role", "")),
                str(u.get("Previous Status", "")),
                str(u.get("New Status", "")),
                int(float(u.get("Completion Percentage") or 0)),
                display_cell_text(str(u.get("Comment", ""))),
                str(u.get("Updated Date", "")),
            ]
            for u in updates
            if str(u.get("Task ID", "")) in task_ids
        ]
        sheets["TaskUpdates"] = (u_headers, u_rows)

    return build_report_workbook_bytes(sheets)
