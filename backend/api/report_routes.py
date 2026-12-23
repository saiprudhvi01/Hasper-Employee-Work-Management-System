"""Reporting summary and downloadable .xlsx Excel export endpoints (RBAC-scoped)."""

from __future__ import annotations

import io

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from backend.api.helpers import can_access_task, ensure_storage_ready, get_manager_team_ids, handle_storage_error
from backend.auth.deps import CurrentUser, get_current_user, require_manager_or_admin
from backend.reports.generator import build_employees_report, build_tasks_report
from backend.storage.engine import DriveExcelStorage, compute_task_metrics
from backend.utils.datetime_utils import is_overdue, today_iso

router = APIRouter(prefix="/api/reports", tags=["Reports"])


@router.get("/summary")
async def report_summary(
    request: Request,
    current_user: CurrentUser = Depends(require_manager_or_admin),
    include_archived: bool = Query(default=False),
):
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)
    try:
        sheets = await storage.read_active_data(use_cache=True)
        employees = sheets.get("Employees", [])
        team_ids = get_manager_team_ids(current_user.employee_id, employees)

        tasks = await storage.search_tasks_across_workbooks(include_archived=include_archived)
        scoped_tasks = [t for t in tasks if can_access_task(current_user, t, team_ids)]
        scoped_emps = (
            employees
            if current_user.role in ("admin", "md")
            else [e for e in employees if str(e.get("Employee ID", "")).strip() in team_ids]
        )

        per_employee = []
        for e in scoped_emps:
            eid = str(e.get("Employee ID", "")).strip()
            e_tasks = [t for t in scoped_tasks if str(t.get("Assigned Employee ID", "")).strip() == eid]
            m = compute_task_metrics(e_tasks)
            per_employee.append(
                {
                    "employee_id": eid,
                    "full_name": str(e.get("Full Name", "")),
                    "department": str(e.get("Department", "")),
                    **m,
                    "completion_rate": round((m["completed_tasks"] / m["total_tasks"]) * 100) if m["total_tasks"] else 0,
                }
            )
        return {
            "overall": compute_task_metrics(scoped_tasks),
            "by_employee": per_employee,
            "include_archived": include_archived,
        }
    except Exception as exc:
        raise handle_storage_error(exc)


@router.get("/export")
async def export_report_xlsx(
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),
    report_type: str = Query(default="tasks", alias="type"),
    employee_id: str = Query(default=""),
    include_archived: bool = Query(default=False),
):
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)
    try:
        sheets = await storage.read_active_data(use_cache=True)
        employees = sheets.get("Employees", [])
        users = sheets.get("Users", [])
        updates = sheets.get("TaskUpdates", [])
        team_ids = get_manager_team_ids(current_user.employee_id, employees)
        rtype = report_type.strip().lower()
        stamp = today_iso()

        if rtype == "employees":
            if current_user.role == "employee":
                raise HTTPException(status_code=403, detail="Employees cannot export the employee directory.")
            scoped_emps = (
                employees
                if current_user.role in ("admin", "md")
                else [e for e in employees if str(e.get("Employee ID", "")).strip() in team_ids]
            )
            data = build_employees_report(scoped_emps, users)
            filename = f"employees_report_{stamp}.xlsx"
        else:
            tasks = await storage.search_tasks_across_workbooks(
                include_archived=include_archived,
                employee_id=(current_user.employee_id if current_user.role == "employee" else (employee_id or None)),
            )
            scoped = [t for t in tasks if can_access_task(current_user, t, team_ids)]
            if rtype == "pending":
                scoped = [t for t in scoped if str(t.get("Status", "")).strip() != "Completed"]
                title = "Pending_Tasks"
            elif rtype == "completed":
                scoped = [t for t in scoped if str(t.get("Status", "")).strip() == "Completed"]
                title = "Completed_Tasks"
            elif rtype == "overdue":
                scoped = [t for t in scoped if is_overdue(t.get("Due Date"), str(t.get("Status", "")))]
                title = "Overdue_Tasks"
            elif rtype == "team":
                title = "Team_Tasks"
            else:
                title = "Tasks_Report"

            data = build_tasks_report(title, scoped, employees, updates=updates)
            filename = f"{title.lower()}_{stamp}.xlsx"

        return StreamingResponse(
            io.BytesIO(data),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise handle_storage_error(exc)
