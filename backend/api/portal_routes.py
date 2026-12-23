"""Dedicated Manager and Employee portal endpoints (strictly RBAC-scoped)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from backend.api.helpers import (
    build_employee_name_map,
    ensure_storage_ready,
    get_manager_team_ids,
    handle_storage_error,
    serialize_employee,
    serialize_task,
    serialize_task_update,
)
from backend.auth.deps import CurrentUser, get_current_user, require_manager_or_admin, require_md_or_admin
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
    """Returns all active Hasper employees so managers can assign tasks to anyone in Hasper."""
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)
    sheets = await storage.read_active_data(use_cache=True)
    employees = sheets.get("Employees", [])
    users = sheets.get("Users", [])
    tasks = sheets.get("Tasks", [])
    name_map = build_employee_name_map(employees)
    user_by_emp = {str(u.get("Employee ID", "")).strip(): u for u in users}
    direct_ids = get_manager_team_ids(current_user.employee_id, employees)

    # All employees working under Hasper (excluding the current user unless they're viewing themselves)
    team_emps = [e for e in employees if str(e.get("Employee ID", "")).strip() != current_user.employee_id]

    members = []
    for e in team_emps:
        eid = str(e.get("Employee ID", "")).strip()
        e_tasks = [t for t in tasks if str(t.get("Assigned Employee ID", "")).strip() == eid]
        item = serialize_employee(e, name_map, user_by_emp.get(eid))
        item["is_direct_report"] = eid in direct_ids
        item["task_stats"] = compute_task_metrics(e_tasks)
        avg_pct = (
            round(sum(int(float(t.get("Completion Percentage") or 0)) for t in e_tasks) / len(e_tasks))
            if e_tasks
            else 0
        )
        item["avg_completion"] = avg_pct
        members.append(item)

    members.sort(key=lambda m: (not m["is_direct_report"], m["full_name"].lower()))
    return {"team": members, "total": len(members)}


@router.get("/md/dashboard")
async def md_dashboard(
    request: Request,
    current_user: CurrentUser = Depends(require_md_or_admin),
):
    """Managing Director live executive overview: shows what every single employee is doing right now."""
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)
    try:
        sheets = await storage.read_active_data(use_cache=True)
        employees = sheets.get("Employees", [])
        users = sheets.get("Users", [])
        tasks = sheets.get("Tasks", [])
        updates = sheets.get("TaskUpdates", [])
        name_map = build_employee_name_map(employees)
        user_by_emp = {str(u.get("Employee ID", "")).strip(): u for u in users}

        overall_metrics = compute_task_metrics(tasks)
        ser_tasks = [serialize_task(t, name_map) for t in tasks]
        ser_updates = [serialize_task_update(u, name_map) for u in updates]
        ser_updates.sort(key=lambda x: x["updated_date"], reverse=True)

        # Group tasks & latest update by employee for instant "what are they doing now?" pulse cards
        tasks_by_emp: dict[str, list[dict]] = {}
        for t in ser_tasks:
            tasks_by_emp.setdefault(t["assigned_employee_id"], []).append(t)

        latest_update_by_emp: dict[str, dict] = {}
        for u in ser_updates:
            latest_update_by_emp.setdefault(u["employee_id"], u)

        employee_pulse = []
        dept_stats: dict[str, dict] = {}
        manager_overview = []

        for e in employees:
            eid = str(e.get("Employee ID", "")).strip()
            u = user_by_emp.get(eid)
            role = str((u or {}).get("Role", "employee")).lower()
            dept = str(e.get("Department", "General")).strip() or "General"
            e_tasks = tasks_by_emp.get(eid, [])
            active_e_tasks = [t for t in e_tasks if t["status"] != "Completed"]
            # Sort active tasks so In Progress & Overdue float to the top
            active_e_tasks.sort(key=lambda x: (not x["is_overdue"], x["status"] != "In Progress", x["due_date"] or "9999-12-31"))
            e_metrics = compute_task_metrics([t for t in tasks if str(t.get("Assigned Employee ID", "")).strip() == eid])

            # Department rollup
            ds = dept_stats.setdefault(dept, {"department": dept, "employees": 0, "total_tasks": 0, "completed_tasks": 0, "overdue_tasks": 0, "in_progress_tasks": 0})
            ds["employees"] += 1
            ds["total_tasks"] += e_metrics["total_tasks"]
            ds["completed_tasks"] += e_metrics["completed_tasks"]
            ds["overdue_tasks"] += e_metrics["overdue_tasks"]
            ds["in_progress_tasks"] += e_metrics["in_progress_tasks"]

            avg_pct = (
                round(sum(t["completion_percentage"] for t in e_tasks) / len(e_tasks))
                if e_tasks
                else 0
            )
            emp_info = serialize_employee(e, name_map, u)
            if role not in ("admin", "md"):
                employee_pulse.append(
                    {
                        **emp_info,
                        "task_stats": e_metrics,
                        "avg_completion": avg_pct,
                        "current_focus_task": active_e_tasks[0] if active_e_tasks else None,
                        "active_tasks_preview": active_e_tasks[:3],
                        "latest_update": latest_update_by_emp.get(eid),
                    }
                )
            if role == "manager":
                direct_team = [m for m in employees if str(m.get("Manager ID", "")).strip() == eid]
                mgr_tasks = [
                    t for t in tasks
                    if str(t.get("Assigned Manager ID", "")).strip() == eid
                ]
                manager_overview.append(
                    {
                        **emp_info,
                        "team_size": len(direct_team),
                        "task_stats": compute_task_metrics(mgr_tasks),
                    }
                )

        # Put employees with overdue or active work first
        employee_pulse.sort(
            key=lambda x: (x["task_stats"]["overdue_tasks"] == 0, x["task_stats"]["in_progress_tasks"] == 0, x["full_name"].lower())
        )
        dept_list = []
        for d in dept_stats.values():
            d["completion_rate"] = round((d["completed_tasks"] / d["total_tasks"]) * 100) if d["total_tasks"] else 0
            dept_list.append(d)
        dept_list.sort(key=lambda d: d["department"].lower())

        total_employees = sum(1 for e in employees if str((user_by_emp.get(str(e.get("Employee ID", "")).strip()) or {}).get("Role", "employee")).lower() not in ("admin", "md"))
        completion_rate = round((overall_metrics["completed_tasks"] / overall_metrics["total_tasks"]) * 100) if overall_metrics["total_tasks"] else 0

        return {
            "stats": {
                "total_employees": total_employees,
                "active_employees": sum(1 for x in employee_pulse if x["account_status"] == "Active"),
                "managers": len(manager_overview),
                "completion_rate": completion_rate,
                "employees_currently_working": sum(1 for x in employee_pulse if x["task_stats"]["in_progress_tasks"] > 0),
                **overall_metrics,
            },
            "employee_pulse": employee_pulse,
            "departments": dept_list,
            "managers": manager_overview,
            "recent_updates": ser_updates[:20],
            "overdue_tasks": [t for t in ser_tasks if t["is_overdue"]][:12],
        }
    except Exception as exc:
        raise handle_storage_error(exc)


@router.get("/md/employees/{employee_id}")
async def md_employee_detail(
    employee_id: str,
    request: Request,
    current_user: CurrentUser = Depends(require_md_or_admin),
):
    """Full live drill-down of one employee's tasks and updates for MD."""
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)
    sheets = await storage.read_active_data(use_cache=True)
    employees = sheets.get("Employees", [])
    users = sheets.get("Users", [])
    tasks = sheets.get("Tasks", [])
    updates = sheets.get("TaskUpdates", [])
    name_map = build_employee_name_map(employees)
    user_by_emp = {str(u.get("Employee ID", "")).strip(): u for u in users}

    emp = next((e for e in employees if str(e.get("Employee ID", "")).strip() == employee_id), None)
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found.")

    e_tasks_raw = [t for t in tasks if str(t.get("Assigned Employee ID", "")).strip() == employee_id]
    e_tasks = [serialize_task(t, name_map) for t in e_tasks_raw]
    e_tasks.sort(key=lambda x: (x["status"] == "Completed", not x["is_overdue"], x["due_date"] or "9999-12-31"))
    e_task_ids = {t["task_id"] for t in e_tasks}
    e_updates = [
        serialize_task_update(u, name_map)
        for u in updates
        if str(u.get("Task ID", "")).strip() in e_task_ids or str(u.get("Employee ID", "")).strip() == employee_id
    ]
    e_updates.sort(key=lambda x: x["updated_date"], reverse=True)

    return {
        "employee": serialize_employee(emp, name_map, user_by_emp.get(employee_id)),
        "stats": compute_task_metrics(e_tasks_raw),
        "tasks": e_tasks,
        "updates": e_updates[:50],
    }


@router.get("/md/activity-logs")
async def md_activity_logs(
    request: Request,
    current_user: CurrentUser = Depends(require_md_or_admin),
):
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)
    logs = await storage.read_activity_logs(limit=200)
    return {"logs": logs, "total": len(logs)}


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
