"""Dedicated Manager and Employee portal endpoints (strictly RBAC-scoped)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from backend.api.helpers import (
    build_employee_name_map,
    ensure_storage_ready,
    get_manager_team_ids,
    handle_storage_error,
    serialize_employee,
    serialize_task,
    serialize_task_update,
)
from backend.auth.deps import CurrentUser, get_current_user, require_manager_or_admin
from backend.storage.engine import DriveExcelStorage, compute_task_metrics

router = APIRouter(prefix="/api", tags=["Portals"])


@router.get("/manager/dashboard")
async def manager_dashboard(
    request: Request,
    current_user: CurrentUser = Depends(require_manager_or_admin),
):
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)
    try:
        sheets = await storage.read_active_data(use_cache=True)
        employees = sheets.get("Employees", [])
        tasks = sheets.get("Tasks", [])
        updates = sheets.get("TaskUpdates", [])
        name_map = build_employee_name_map(employees)
        team_ids = get_manager_team_ids(current_user.employee_id, employees)

        if current_user.role == "admin":
            team_emps = employees
            team_tasks = tasks
        else:
            team_emps = [e for e in employees if str(e.get("Employee ID", "")).strip() in team_ids]
            team_tasks = [
                t
                for t in tasks
                if str(t.get("Assigned Manager ID", "")).strip() == current_user.employee_id
                or str(t.get("Assigned Employee ID", "")).strip() in team_ids
            ]

        metrics = compute_task_metrics(team_tasks)
        ser_tasks = [serialize_task(t, name_map) for t in team_tasks]
        team_task_ids = {t["task_id"] for t in ser_tasks}
        recent_updates = [
            serialize_task_update(u, name_map)
            for u in updates
            if str(u.get("Task ID", "")).strip() in team_task_ids
        ]
        recent_updates.sort(key=lambda x: x["updated_date"], reverse=True)

        return {
            "stats": {
                "team_size": len(team_emps),
                "active_team_members": sum(1 for e in team_emps if str(e.get("Account Status", "")).lower() == "active"),
                **metrics,
            },
            "overdue_tasks": [t for t in ser_tasks if t["is_overdue"]][:8],
            "recent_tasks": sorted(ser_tasks, key=lambda x: x["updated_date"], reverse=True)[:8],
            "recent_updates": recent_updates[:12],
        }
    except Exception as exc:
        raise handle_storage_error(exc)


@router.get("/manager/team")
async def manager_team(
    request: Request,
    current_user: CurrentUser = Depends(require_manager_or_admin),
):
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)
    sheets = await storage.read_active_data(use_cache=True)
    employees = sheets.get("Employees", [])
    users = sheets.get("Users", [])
    tasks = sheets.get("Tasks", [])
    name_map = build_employee_name_map(employees)
    user_by_emp = {str(u.get("Employee ID", "")).strip(): u for u in users}
    team_ids = get_manager_team_ids(current_user.employee_id, employees)

    if current_user.role == "admin":
        team_emps = [e for e in employees if str(e.get("Employee ID", "")).strip() != current_user.employee_id]
    else:
        team_emps = [e for e in employees if str(e.get("Employee ID", "")).strip() in team_ids]

    members = []
    for e in team_emps:
        eid = str(e.get("Employee ID", "")).strip()
        e_tasks = [t for t in tasks if str(t.get("Assigned Employee ID", "")).strip() == eid]
        item = serialize_employee(e, name_map, user_by_emp.get(eid))
        item["task_stats"] = compute_task_metrics(e_tasks)
        avg_pct = (
            round(sum(int(float(t.get("Completion Percentage") or 0)) for t in e_tasks) / len(e_tasks))
            if e_tasks
            else 0
        )
        item["avg_completion"] = avg_pct
        members.append(item)

    return {"team": members, "total": len(members)}


@router.get("/employee/dashboard")
async def employee_dashboard(
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),
):
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)
    try:
        sheets = await storage.read_active_data(use_cache=True)
        employees = sheets.get("Employees", [])
        tasks = sheets.get("Tasks", [])
        updates = sheets.get("TaskUpdates", [])
        name_map = build_employee_name_map(employees)

        my_tasks = [t for t in tasks if str(t.get("Assigned Employee ID", "")).strip() == current_user.employee_id]
        metrics = compute_task_metrics(my_tasks)
        ser_tasks = [serialize_task(t, name_map) for t in my_tasks]
        ser_tasks.sort(key=lambda x: (x["status"] == "Completed", x["due_date"] or "9999-12-31"))

        my_task_ids = {t["task_id"] for t in ser_tasks}
        my_updates = [
            serialize_task_update(u, name_map)
            for u in updates
            if str(u.get("Task ID", "")).strip() in my_task_ids
        ]
        my_updates.sort(key=lambda x: x["updated_date"], reverse=True)

        return {
            "stats": metrics,
            "active_tasks": [t for t in ser_tasks if t["status"] != "Completed"][:10],
            "overdue_tasks": [t for t in ser_tasks if t["is_overdue"]],
            "recent_updates": my_updates[:10],
        }
    except Exception as exc:
        raise handle_storage_error(exc)


@router.get("/employee/history")
async def employee_history(
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),
):
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)
    employees = await storage.get_employees(use_cache=True)
    name_map = build_employee_name_map(employees)
    all_my_tasks = await storage.search_tasks_across_workbooks(
        include_archived=True,
        employee_id=current_user.employee_id,
    )
    completed = [
        serialize_task(t, name_map) for t in all_my_tasks if str(t.get("Status", "")).strip() == "Completed"
    ]
    completed.sort(key=lambda x: x["updated_date"], reverse=True)

    active_updates = await storage.get_task_updates(use_cache=True)
    my_task_ids = {str(t.get("Task ID", "")).strip() for t in all_my_tasks}
    ser_updates = [
        serialize_task_update(u, name_map)
        for u in active_updates
        if str(u.get("Task ID", "")).strip() in my_task_ids
    ]
    ser_updates.sort(key=lambda x: x["updated_date"], reverse=True)
    return {"completed_tasks": completed, "updates": ser_updates[:100]}
