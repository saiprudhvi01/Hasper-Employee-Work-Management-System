"""Task management endpoints with strict server-side RBAC and indexed historical search."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from backend.api.helpers import (
    build_employee_name_map,
    can_access_task,
    ensure_storage_ready,
    get_manager_team_ids,
    handle_storage_error,
    serialize_task,
    serialize_task_update,
)
from backend.api.schemas import (
    TaskAdminUpdateRequest,
    TaskCommentRequest,
    TaskCreateRequest,
    TaskProgressRequest,
)
from backend.auth.deps import CurrentUser, get_current_user, require_manager_or_admin
from backend.storage.engine import DriveExcelStorage
from backend.utils.datetime_utils import format_date_str, today_iso, utc_now_iso
from backend.utils.ids import new_task_id, new_update_id
from backend.utils.validation import (
    sanitize_cell_text,
    validate_percentage,
    validate_priority,
    validate_task_status,
)

router = APIRouter(prefix="/api/tasks", tags=["Tasks"])


@router.get("")
async def list_tasks(
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),
    q: str = Query(default=""),
    status_filter: str = Query(default="", alias="status"),
    priority: str = Query(default=""),
    employee_id: str = Query(default=""),
    manager_id: str = Query(default=""),
    date_from: str = Query(default=""),
    date_to: str = Query(default=""),
    include_archived: bool = Query(default=False),
    archived_only: bool = Query(default=False),
):
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)
    try:
        employees = await storage.get_employees(use_cache=True)
        name_map = build_employee_name_map(employees)
        team_ids = get_manager_team_ids(current_user.employee_id, employees)

        # Enforce role scoping on filters before querying
        scoped_employee_id = employee_id or None
        if current_user.role == "employee":
            scoped_employee_id = current_user.employee_id

        tasks = await storage.search_tasks_across_workbooks(
            include_archived=include_archived or archived_only,
            status=status_filter or None,
            employee_id=scoped_employee_id,
            manager_id=(manager_id or None) if current_user.role == "admin" else None,
            date_from=date_from or None,
            date_to=date_to or None,
            query=q or None,
        )

        # Post-filter strict RBAC, archived_only, and priority
        filtered = []
        for t in tasks:
            if not can_access_task(current_user, t, team_ids):
                continue
            if archived_only and t.get("_workbook_status", "ACTIVE") != "ARCHIVED":
                continue
            if priority and str(t.get("Priority", "")).strip().lower() != priority.strip().lower():
                continue
            filtered.append(serialize_task(t, name_map))

        filtered.sort(key=lambda x: x["updated_date"] or x["created_date"], reverse=True)
        return {"tasks": filtered, "total": len(filtered)}
    except Exception as exc:
        raise handle_storage_error(exc)


@router.get("/{task_id}")
async def get_task_detail(
    task_id: str,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),
):
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)
    try:
        found = await storage.get_task_with_history(task_id)
        if not found:
            raise HTTPException(status_code=404, detail=f"Task '{task_id}' not found.")
        task_row, update_rows = found
        employees = await storage.get_employees(use_cache=True)
        name_map = build_employee_name_map(employees)
        team_ids = get_manager_team_ids(current_user.employee_id, employees)

        if not can_access_task(current_user, task_row, team_ids):
            raise HTTPException(status_code=403, detail="You do not have permission to view this task.")

        updates = [serialize_task_update(u, name_map) for u in update_rows]
        updates.sort(key=lambda x: x["updated_date"], reverse=True)
        return {"task": serialize_task(task_row, name_map), "updates": updates}
    except HTTPException:
        raise
    except Exception as exc:
        raise handle_storage_error(exc)


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_task(
    payload: TaskCreateRequest,
    request: Request,
    current_user: CurrentUser = Depends(require_manager_or_admin),
):
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)
    employees = await storage.get_employees(use_cache=True)
    name_map = build_employee_name_map(employees)
    target_emp = next(
        (e for e in employees if str(e.get("Employee ID", "")).strip() == payload.assigned_employee_id),
        None,
    )
    if not target_emp:
        raise HTTPException(status_code=404, detail=f"Employee '{payload.assigned_employee_id}' not found.")
    if str(target_emp.get("Account Status", "")).lower() != "active":
        raise HTTPException(status_code=400, detail="Cannot assign a task to an inactive employee.")

    if current_user.role == "manager":
        team_ids = get_manager_team_ids(current_user.employee_id, employees)
        if payload.assigned_employee_id not in team_ids and payload.assigned_employee_id != current_user.employee_id:
            raise HTTPException(
                status_code=403,
                detail="Managers can only assign tasks to employees on their assigned team.",
            )
        assigned_manager_id = current_user.employee_id
    else:
        assigned_manager_id = payload.assigned_manager_id.strip() or str(target_emp.get("Manager ID", "")).strip() or current_user.employee_id

    try:
        priority = validate_priority(payload.priority)
        start_d = format_date_str(payload.start_date) or today_iso()
        due_d = format_date_str(payload.due_date)
        if not due_d:
            raise ValueError("Please provide a valid due date (YYYY-MM-DD).")
        if due_d < start_d:
            raise ValueError("Due date cannot be earlier than start date.")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    now = utc_now_iso()
    tid = new_task_id()
    task_row = {
        "Task ID": tid,
        "Task Title": sanitize_cell_text(payload.task_title, 180),
        "Description": sanitize_cell_text(payload.description, 2000),
        "Assigned Employee ID": payload.assigned_employee_id,
        "Assigned Manager ID": assigned_manager_id,
        "Priority": priority,
        "Start Date": start_d,
        "Due Date": due_d,
        "Status": "Not Started",
        "Completion Percentage": 0,
        "Created Date": now,
        "Updated Date": now,
        "Employee Comments": "",
        "Manager Comments": "",
    }
    try:
        out = await storage.execute_write(
            op_type="create_task",
            payload={
                "task": task_row,
                "initial_update_id": new_update_id(),
                "actor_employee_id": current_user.employee_id,
                "actor_role": current_user.role,
            },
            target_record=tid,
            actor_user_id=current_user.user_id,
            activity_action="TASK_CREATED",
            activity_description=f"Task {tid} '{task_row['Task Title']}' assigned to {payload.assigned_employee_id}.",
            idempotency_key=payload.idempotency_key.strip(),
        )
        return {
            "success": True,
            "operation_id": out["operation_id"],
            "task": serialize_task(out["result"]["task"], name_map),
            "warning": out.get("warning"),
            "rotation": out.get("rotation"),
        }
    except Exception as exc:
        raise handle_storage_error(exc)


@router.put("/{task_id}")
async def update_task_admin_or_manager(
    task_id: str,
    payload: TaskAdminUpdateRequest,
    request: Request,
    current_user: CurrentUser = Depends(require_manager_or_admin),
):
    """Admin or owning Manager edits full task metadata. Employees are strictly forbidden."""
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)
    found = await storage.get_task_with_history(task_id)
    if not found:
        raise HTTPException(status_code=404, detail=f"Task '{task_id}' not found.")
    task_row, _ = found
    if task_row.get("_workbook_status") == "ARCHIVED":
        raise HTTPException(status_code=400, detail="Archived tasks are read-only.")

    employees = await storage.get_employees(use_cache=True)
    name_map = build_employee_name_map(employees)
    team_ids = get_manager_team_ids(current_user.employee_id, employees)
    if not can_access_task(current_user, task_row, team_ids):
        raise HTTPException(status_code=403, detail="You do not have permission to edit this task.")

    fields: dict[str, object] = {}
    try:
        if payload.task_title is not None:
            fields["Task Title"] = sanitize_cell_text(payload.task_title, 180)
        if payload.description is not None:
            fields["Description"] = sanitize_cell_text(payload.description, 2000)
        if payload.priority is not None:
            fields["Priority"] = validate_priority(payload.priority)
        if payload.status is not None:
            fields["Status"] = validate_task_status(payload.status)
        if payload.completion_percentage is not None:
            fields["Completion Percentage"] = validate_percentage(payload.completion_percentage)
        if payload.start_date is not None:
            fields["Start Date"] = format_date_str(payload.start_date)
        if payload.due_date is not None:
            fields["Due Date"] = format_date_str(payload.due_date)
        if payload.assigned_employee_id is not None:
            if current_user.role == "manager" and payload.assigned_employee_id not in team_ids:
                raise HTTPException(status_code=403, detail="Managers can only reassign tasks within their team.")
            if not any(str(e.get("Employee ID", "")).strip() == payload.assigned_employee_id for e in employees):
                raise HTTPException(status_code=404, detail="Target employee not found.")
            fields["Assigned Employee ID"] = payload.assigned_employee_id
        if payload.assigned_manager_id is not None and current_user.role == "admin":
            fields["Assigned Manager ID"] = payload.assigned_manager_id
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    comment = sanitize_cell_text(payload.manager_comment, 1500) if payload.manager_comment.strip() else ""
    if not fields and not comment:
        raise HTTPException(status_code=400, detail="No updates provided.")

    try:
        out = await storage.execute_write(
            op_type="update_task_admin",
            payload={
                "task_id": task_id,
                "fields": fields,
                "comment": comment,
                "update_id": new_update_id(),
                "actor_employee_id": current_user.employee_id,
                "actor_role": current_user.role,
            },
            target_record=task_id,
            actor_user_id=current_user.user_id,
            activity_action="TASK_UPDATED",
            activity_description=f"Task {task_id} updated by {current_user.role} '{current_user.username}'.",
        )
        return {
            "success": True,
            "operation_id": out["operation_id"],
            "task": serialize_task(out["result"]["task"], name_map),
            "warning": out.get("warning"),
            "rotation": out.get("rotation"),
        }
    except Exception as exc:
        raise handle_storage_error(exc)


@router.post("/{task_id}/progress")
async def update_task_progress(
    task_id: str,
    payload: TaskProgressRequest,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),
):
    """Employees update ONLY status, completion percentage, and progress comment."""
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)
    found = await storage.get_task_with_history(task_id)
    if not found:
        raise HTTPException(status_code=404, detail=f"Task '{task_id}' not found.")
    task_row, _ = found
    if task_row.get("_workbook_status") == "ARCHIVED":
        raise HTTPException(status_code=400, detail="Archived tasks are read-only.")

    employees = await storage.get_employees(use_cache=True)
    name_map = build_employee_name_map(employees)
    team_ids = get_manager_team_ids(current_user.employee_id, employees)
    if not can_access_task(current_user, task_row, team_ids):
        raise HTTPException(status_code=403, detail="You can only update your own assigned tasks.")

    try:
        new_status = validate_task_status(payload.status)
        new_pct = validate_percentage(payload.completion_percentage)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    # Respect admin setting for employee On Hold permission
    if current_user.role == "employee" and new_status == "On Hold":
        cfg = await storage.get_config(use_cache=True)
        if str(cfg.get("allow_employee_on_hold", "true")).lower() == "false":
            raise HTTPException(status_code=403, detail="Setting tasks to 'On Hold' is disabled by administrator policy.")

    comment = sanitize_cell_text(payload.comment, 1500)
    try:
        out = await storage.execute_write(
            op_type="update_task_progress",
            payload={
                "task_id": task_id,
                "new_status": new_status,
                "completion_percentage": new_pct,
                "comment": comment,
                "update_id": new_update_id(),
                "actor_employee_id": current_user.employee_id,
                "actor_role": current_user.role,
            },
            target_record=task_id,
            actor_user_id=current_user.user_id,
            activity_action="TASK_PROGRESS_UPDATED",
            activity_description=(
                f"Task {task_id} progress updated to {new_status} ({new_pct}%) by '{current_user.username}'."
            ),
            idempotency_key=payload.idempotency_key.strip(),
        )
        return {
            "success": True,
            "operation_id": out["operation_id"],
            "task": serialize_task(out["result"]["task"], name_map),
            "update": serialize_task_update(out["result"]["update"], name_map),
            "warning": out.get("warning"),
            "rotation": out.get("rotation"),
        }
    except Exception as exc:
        raise handle_storage_error(exc)


@router.post("/{task_id}/comment")
async def add_manager_comment(
    task_id: str,
    payload: TaskCommentRequest,
    request: Request,
    current_user: CurrentUser = Depends(require_manager_or_admin),
):
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)
    found = await storage.get_task_with_history(task_id)
    if not found:
        raise HTTPException(status_code=404, detail=f"Task '{task_id}' not found.")
    task_row, _ = found
    if task_row.get("_workbook_status") == "ARCHIVED":
        raise HTTPException(status_code=400, detail="Archived tasks are read-only.")

    employees = await storage.get_employees(use_cache=True)
    name_map = build_employee_name_map(employees)
    team_ids = get_manager_team_ids(current_user.employee_id, employees)
    if not can_access_task(current_user, task_row, team_ids):
        raise HTTPException(status_code=403, detail="You do not have permission to comment on this task.")

    comment = sanitize_cell_text(payload.comment, 1500)
    try:
        out = await storage.execute_write(
            op_type="add_manager_comment",
            payload={
                "task_id": task_id,
                "fields": {},
                "comment": comment,
                "update_id": new_update_id(),
                "actor_employee_id": current_user.employee_id,
                "actor_role": current_user.role,
            },
            target_record=task_id,
            actor_user_id=current_user.user_id,
            activity_action="MANAGER_COMMENT_ADDED",
            activity_description=f"Feedback added on task {task_id} by {current_user.role} '{current_user.username}'.",
        )
        return {
            "success": True,
            "operation_id": out["operation_id"],
            "task": serialize_task(out["result"]["task"], name_map),
            "update": serialize_task_update(out["result"]["update"], name_map),
        }
    except Exception as exc:
        raise handle_storage_error(exc)
