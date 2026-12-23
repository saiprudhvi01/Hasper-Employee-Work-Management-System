"""Administrator-only endpoints: employees, managers, users, logs, storage, rotation, settings."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from backend.api.helpers import (
    build_employee_name_map,
    ensure_storage_ready,
    handle_storage_error,
    serialize_employee,
    serialize_task,
    serialize_user,
)
from backend.api.schemas import (
    EmployeeCreateRequest,
    EmployeeStatusRequest,
    EmployeeUpdateRequest,
    ResetPasswordRequest,
    RotateRequest,
    SettingsUpdateRequest,
    UserCreateRequest,
    UserUpdateRequest,
)
from datetime import timedelta

from pydantic import BaseModel, Field

from backend.auth.deps import CurrentUser, require_admin
from backend.auth.security import hash_password
from backend.recovery.manager import RecoveryManager
from backend.storage.engine import DriveExcelStorage, compute_task_metrics
from backend.utils.datetime_utils import format_date_str, today_iso, utc_now, utc_now_iso
from backend.utils.ids import new_employee_id, new_user_id
from backend.utils.validation import (
    sanitize_cell_text,
    validate_email,
    validate_password,
    validate_role,
    validate_username,
)

router = APIRouter(prefix="/api/admin", tags=["Admin"], dependencies=[Depends(require_admin)])


@router.get("/dashboard")
async def admin_dashboard(request: Request):
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)
    try:
        sheets = await storage.read_active_data(use_cache=True)
        employees = sheets.get("Employees", [])
        users = sheets.get("Users", [])
        tasks = sheets.get("Tasks", [])
        name_map = build_employee_name_map(employees)
        metrics = compute_task_metrics(tasks)

        active_employees = sum(1 for e in employees if str(e.get("Account Status", "")).lower() == "active")
        managers_count = sum(
            1 for u in users if str(u.get("Role", "")).lower() == "manager" and str(u.get("Account Status", "")).lower() == "active"
        )
        admins_count = sum(1 for u in users if str(u.get("Role", "")).lower() == "admin")

        serialized_tasks = [serialize_task(t, name_map) for t in tasks]
        overdue_list = [t for t in serialized_tasks if t["is_overdue"]][:8]
        recent_tasks = sorted(serialized_tasks, key=lambda x: x["updated_date"], reverse=True)[:8]
        recent_logs = await storage.read_activity_logs(limit=12)

        # Department breakdown
        dept_counts: dict[str, int] = {}
        for e in employees:
            d = str(e.get("Department", "General")).strip() or "General"
            dept_counts[d] = dept_counts.get(d, 0) + 1

        # Lightweight cached storage summary (keeps dashboard fast & avoids extra uncached Drive downloads)
        storage_warnings = []
        quota_summary = None
        journal_attention = 0
        active_size_mb = 0.0
        try:
            quota_summary = await storage.get_storage_quota(refresh=False)
            master = await storage.read_master_index(use_cache=True)
            active_wb = next(
                (w for w in master.get("Workbooks", []) if str(w.get("Status", "")).upper() == "ACTIVE"),
                None,
            )
            if active_wb:
                active_size_mb = round(int(active_wb.get("FileSizeBytes") or 0) / (1024 * 1024), 3)
            rec = storage.last_recovery_report or {}
            journal_attention = int(rec.get("needs_admin_attention") or 0)
            if journal_attention:
                storage_warnings.append(f"{journal_attention} operation journal record(s) require inspection or recovery.")
        except Exception:
            pass

        return {
            "stats": {
                "total_employees": len(employees),
                "active_employees": active_employees,
                "inactive_employees": len(employees) - active_employees,
                "managers": managers_count,
                "admins": admins_count,
                "total_users": len(users),
                **metrics,
            },
            "department_breakdown": dept_counts,
            "overdue_tasks": overdue_list,
            "recent_tasks": recent_tasks,
            "recent_activity": recent_logs,
            "storage_summary": {
                "active_workbook": storage.active_workbook_name,
                "active_size_mb": active_size_mb,
                "quota": quota_summary,
                "warnings": storage_warnings,
                "journal_attention": journal_attention,
                "last_successful_write_at": storage.last_successful_write_at,
                "last_recovery_report": storage.last_recovery_report,
            },
        }
    except Exception as exc:
        raise handle_storage_error(exc)


@router.get("/employees")
async def list_employees(
    request: Request,
    q: str = Query(default=""),
    department: str = Query(default=""),
    status_filter: str = Query(default="", alias="status"),
):
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)
    sheets = await storage.read_active_data(use_cache=True)
    employees = sheets.get("Employees", [])
    users = sheets.get("Users", [])
    name_map = build_employee_name_map(employees)
    user_by_emp = {str(u.get("Employee ID", "")).strip(): u for u in users}

    q_low = q.strip().lower()
    items = []
    for e in employees:
        eid = str(e.get("Employee ID", "")).strip()
        if department and str(e.get("Department", "")).strip().lower() != department.strip().lower():
            continue
        if status_filter and str(e.get("Account Status", "")).strip().lower() != status_filter.strip().lower():
            continue
        if q_low:
            hay = f"{eid} {e.get('Full Name', '')} {e.get('Email', '')} {e.get('Department', '')} {e.get('Designation', '')}".lower()
            if q_low not in hay:
                continue
        items.append(serialize_employee(e, name_map, user_by_emp.get(eid)))
    departments = sorted({str(e.get("Department", "")).strip() for e in employees if e.get("Department")})
    return {"employees": items, "departments": departments, "total": len(items)}


@router.post("/employees", status_code=status.HTTP_201_CREATED)
async def create_employee(
    payload: EmployeeCreateRequest,
    request: Request,
    current_user: CurrentUser = Depends(require_admin),
):
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)
    try:
        email = validate_email(payload.email)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    now = utc_now_iso()
    emp_id = new_employee_id()
    emp_row = {
        "Employee ID": emp_id,
        "Full Name": sanitize_cell_text(payload.full_name, 120),
        "Email": email,
        "Phone": sanitize_cell_text(payload.phone, 40),
        "Department": sanitize_cell_text(payload.department, 80),
        "Designation": sanitize_cell_text(payload.designation, 80),
        "Manager ID": sanitize_cell_text(payload.manager_id, 40),
        "Joining Date": format_date_str(payload.joining_date) or today_iso(),
        "Account Status": "Active",
        "Created Date": now,
    }

    try:
        if payload.create_account:
            cfg = await storage.get_config(use_cache=True)
            min_len = int(float(cfg.get("password_min_length", 8)))
            username = validate_username(payload.username)
            password = validate_password(payload.password, min_length=min_len)
            role = validate_role(payload.role)
            usr_id = new_user_id()
            usr_row = {
                "User ID": usr_id,
                "Employee ID": emp_id,
                "Username": username,
                "Password Hash": hash_password(password),
                "Role": role,
                "Account Status": "Active",
                "Created Date": now,
                "Last Login": "",
                "Token Version": 1,
            }
            out = await storage.execute_write(
                op_type="create_user",
                payload={"employee": emp_row, "user": usr_row},
                target_record=emp_id,
                actor_user_id=current_user.user_id,
                activity_action="EMPLOYEE_AND_ACCOUNT_CREATED",
                activity_description=f"Added employee {emp_row['Full Name']} ({emp_id}) with login '{username}' ({role}).",
            )
            return {
                "success": True,
                "operation_id": out["operation_id"],
                "employee": serialize_employee(emp_row, user_row=usr_row),
                "warning": out.get("warning"),
            }

        out = await storage.execute_write(
            op_type="add_employee",
            payload=emp_row,
            target_record=emp_id,
            actor_user_id=current_user.user_id,
            activity_action="EMPLOYEE_CREATED",
            activity_description=f"Added employee {emp_row['Full Name']} ({emp_id}).",
        )
        return {
            "success": True,
            "operation_id": out["operation_id"],
            "employee": serialize_employee(emp_row),
            "warning": out.get("warning"),
        }
    except Exception as exc:
        raise handle_storage_error(exc)


@router.put("/employees/{employee_id}")
async def update_employee(
    employee_id: str,
    payload: EmployeeUpdateRequest,
    request: Request,
    current_user: CurrentUser = Depends(require_admin),
):
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)
    fields: dict[str, str] = {}
    if payload.full_name is not None:
        fields["Full Name"] = sanitize_cell_text(payload.full_name, 120)
    if payload.email is not None:
        try:
            fields["Email"] = validate_email(payload.email)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
    if payload.phone is not None:
        fields["Phone"] = sanitize_cell_text(payload.phone, 40)
    if payload.department is not None:
        fields["Department"] = sanitize_cell_text(payload.department, 80)
    if payload.designation is not None:
        fields["Designation"] = sanitize_cell_text(payload.designation, 80)
    if payload.manager_id is not None:
        if payload.manager_id == employee_id:
            raise HTTPException(status_code=400, detail="An employee cannot be their own manager.")
        fields["Manager ID"] = sanitize_cell_text(payload.manager_id, 40)
    if payload.joining_date is not None:
        fields["Joining Date"] = format_date_str(payload.joining_date)

    if not fields:
        raise HTTPException(status_code=400, detail="No fields provided to update.")

    try:
        out = await storage.execute_write(
            op_type="update_employee",
            payload={"employee_id": employee_id, "fields": fields},
            target_record=employee_id,
            actor_user_id=current_user.user_id,
            activity_action="EMPLOYEE_UPDATED",
            activity_description=f"Updated employee {employee_id}: {', '.join(fields.keys())}.",
        )
        return {
            "success": True,
            "operation_id": out["operation_id"],
            "employee": serialize_employee(out["result"]["employee"]),
        }
    except Exception as exc:
        raise handle_storage_error(exc)


@router.post("/employees/{employee_id}/status")
async def set_employee_status(
    employee_id: str,
    payload: EmployeeStatusRequest,
    request: Request,
    current_user: CurrentUser = Depends(require_admin),
):
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)
    st_val = payload.account_status.strip().title()
    if st_val not in ("Active", "Inactive"):
        raise HTTPException(status_code=400, detail="Account status must be 'Active' or 'Inactive'.")
    if employee_id == current_user.employee_id and st_val == "Inactive":
        raise HTTPException(status_code=400, detail="You cannot deactivate your own administrator account.")

    try:
        out = await storage.execute_write(
            op_type="deactivate_employee",
            payload={"employee_id": employee_id, "status": st_val},
            target_record=employee_id,
            actor_user_id=current_user.user_id,
            activity_action="EMPLOYEE_STATUS_CHANGED",
            activity_description=f"Set employee {employee_id} status to {st_val}.",
        )
        return {"success": True, "operation_id": out["operation_id"], **out["result"]}
    except Exception as exc:
        raise handle_storage_error(exc)


@router.get("/managers")
async def list_managers(request: Request):
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)
    sheets = await storage.read_active_data(use_cache=True)
    employees = sheets.get("Employees", [])
    users = sheets.get("Users", [])
    tasks = sheets.get("Tasks", [])
    name_map = build_employee_name_map(employees)
    user_by_emp = {str(u.get("Employee ID", "")).strip(): u for u in users}

    managers = []
    for e in employees:
        eid = str(e.get("Employee ID", "")).strip()
        u = user_by_emp.get(eid)
        if not u or str(u.get("Role", "")).lower() not in ("manager", "admin"):
            continue
        team = [m for m in employees if str(m.get("Manager ID", "")).strip() == eid]
        team_ids = {str(m.get("Employee ID", "")).strip() for m in team}
        mgr_tasks = [
            t
            for t in tasks
            if str(t.get("Assigned Manager ID", "")).strip() == eid
            or str(t.get("Assigned Employee ID", "")).strip() in team_ids
        ]
        item = serialize_employee(e, name_map, u)
        item["team_size"] = len(team)
        item["team_members"] = [
            {"employee_id": str(m.get("Employee ID", "")), "full_name": str(m.get("Full Name", ""))} for m in team
        ]
        item["task_stats"] = compute_task_metrics(mgr_tasks)
        managers.append(item)
    return {"managers": managers}


@router.get("/users")
async def list_users(request: Request):
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)
    sheets = await storage.read_active_data(use_cache=True)
    employees = sheets.get("Employees", [])
    users = sheets.get("Users", [])
    name_map = build_employee_name_map(employees)
    return {"users": [serialize_user(u, name_map) for u in users]}


@router.post("/users", status_code=status.HTTP_201_CREATED)
async def create_user_account(
    payload: UserCreateRequest,
    request: Request,
    current_user: CurrentUser = Depends(require_admin),
):
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)
    emp = await storage.get_employee_by_id(payload.employee_id)
    if not emp:
        raise HTTPException(status_code=404, detail=f"Employee '{payload.employee_id}' not found.")

    cfg = await storage.get_config(use_cache=True)
    min_len = int(float(cfg.get("password_min_length", 8)))
    try:
        username = validate_username(payload.username)
        password = validate_password(payload.password, min_length=min_len)
        role = validate_role(payload.role)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    usr_id = new_user_id()
    usr_row = {
        "User ID": usr_id,
        "Employee ID": payload.employee_id,
        "Username": username,
        "Password Hash": hash_password(password),
        "Role": role,
        "Account Status": "Active",
        "Created Date": utc_now_iso(),
        "Last Login": "",
        "Token Version": 1,
    }
    try:
        out = await storage.execute_write(
            op_type="create_user",
            payload={"user": usr_row},
            target_record=usr_id,
            actor_user_id=current_user.user_id,
            activity_action="USER_ACCOUNT_CREATED",
            activity_description=f"Created login '{username}' ({role}) for employee {payload.employee_id}.",
        )
        return {
            "success": True,
            "operation_id": out["operation_id"],
            "user": serialize_user(usr_row, {payload.employee_id: str(emp.get("Full Name", ""))}),
        }
    except Exception as exc:
        raise handle_storage_error(exc)


@router.put("/users/{user_id}")
async def update_user(
    user_id: str,
    payload: UserUpdateRequest,
    request: Request,
    current_user: CurrentUser = Depends(require_admin),
):
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)
    fields: dict[str, str] = {}
    if payload.role is not None:
        try:
            fields["Role"] = validate_role(payload.role)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        if user_id == current_user.user_id and fields["Role"] != "admin":
            raise HTTPException(status_code=400, detail="You cannot remove your own admin role.")
    if payload.account_status is not None:
        st_val = payload.account_status.strip().title()
        if st_val not in ("Active", "Inactive"):
            raise HTTPException(status_code=400, detail="Account status must be 'Active' or 'Inactive'.")
        if user_id == current_user.user_id and st_val != "Active":
            raise HTTPException(status_code=400, detail="You cannot deactivate your own admin account.")
        fields["Account Status"] = st_val

    if not fields:
        raise HTTPException(status_code=400, detail="No changes provided.")

    try:
        out = await storage.execute_write(
            op_type="update_user",
            payload={"user_id": user_id, "fields": fields},
            target_record=user_id,
            actor_user_id=current_user.user_id,
            activity_action="USER_UPDATED",
            activity_description=f"Updated user {user_id}: {fields}.",
        )
        return {"success": True, "operation_id": out["operation_id"], "user": out["result"]["user"]}
    except Exception as exc:
        raise handle_storage_error(exc)


@router.post("/users/{user_id}/reset-password")
async def reset_user_password(
    user_id: str,
    payload: ResetPasswordRequest,
    request: Request,
    current_user: CurrentUser = Depends(require_admin),
):
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)
    cfg = await storage.get_config(use_cache=True)
    min_len = int(float(cfg.get("password_min_length", 8)))
    try:
        validate_password(payload.new_password, min_length=min_len)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    try:
        out = await storage.execute_write(
            op_type="reset_password",
            payload={"user_id": user_id, "password_hash": hash_password(payload.new_password)},
            target_record=user_id,
            actor_user_id=current_user.user_id,
            activity_action="PASSWORD_RESET_BY_ADMIN",
            activity_description=f"Administrator reset password for user {user_id}.",
        )
        return {
            "success": True,
            "operation_id": out["operation_id"],
            "message": "Password reset successfully. Previous sessions have been invalidated.",
        }
    except Exception as exc:
        raise handle_storage_error(exc)


@router.get("/activity-logs")
async def get_activity_logs(
    request: Request,
    q: str = Query(default=""),
    action: str = Query(default=""),
    limit: int = Query(default=300, ge=1, le=2000),
):
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)
    logs = await storage.read_activity_logs(limit=limit)
    q_low = q.strip().lower()
    if action:
        logs = [l for l in logs if action.lower() in l["action"].lower()]
    if q_low:
        logs = [
            l
            for l in logs
            if q_low in f"{l['activity_id']} {l['user_id']} {l['action']} {l['description']}".lower()
        ]
    return {"logs": logs, "total": len(logs)}


@router.get("/storage/status")
async def storage_status(request: Request):
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)
    try:
        return await storage.get_storage_status()
    except Exception as exc:
        raise handle_storage_error(exc)


@router.get("/workbooks")
async def list_workbooks(request: Request):
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)
    master = await storage.read_master_index(use_cache=False)
    return {
        "folders": master.get("Folders", []),
        "workbooks": master.get("Workbooks", []),
        "meta": master.get("SystemMeta", []),
        "task_index_count": len(master.get("TaskLocationIndex", [])),
    }


@router.post("/storage/rotate")
async def trigger_manual_rotation(
    payload: RotateRequest,
    request: Request,
    current_user: CurrentUser = Depends(require_admin),
):
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)
    try:
        out = await storage.execute_write(
            op_type="rotate_workbook",
            payload={"reason": payload.reason},
            target_record=storage.active_workbook_id,
            actor_user_id=current_user.user_id,
        )
        return {"success": True, **out}
    except Exception as exc:
        raise handle_storage_error(exc)


@router.post("/storage/recover")
async def trigger_recovery_check(request: Request):
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)
    report = await RecoveryManager(storage).run_startup_recovery()
    return {"success": True, "report": report}


@router.get("/settings")
async def get_settings_route(request: Request):
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)
    records = await storage.get_config_records()
    return {"settings": records}


@router.put("/settings")
async def update_settings_route(
    payload: SettingsUpdateRequest,
    request: Request,
    current_user: CurrentUser = Depends(require_admin),
):
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)
    allowed_keys = {
        "organization_name",
        "warning_size_mb",
        "rotate_size_mb",
        "rotate_max_tasks",
        "quota_warning_mb",
        "quota_stop_mb",
        "cache_ttl_seconds",
        "password_min_length",
        "allow_employee_on_hold",
    }
    updates: dict[str, str] = {}
    for k, v in payload.settings.items():
        if k not in allowed_keys:
            continue
        val = str(v).strip()
        if k in ("warning_size_mb", "rotate_size_mb", "quota_warning_mb", "quota_stop_mb"):
            num = float(val)
            if num <= 0:
                raise HTTPException(status_code=400, detail=f"{k} must be greater than 0.")
            val = str(num)
        elif k in ("rotate_max_tasks", "cache_ttl_seconds", "password_min_length"):
            num_i = int(float(val))
            if num_i < 1:
                raise HTTPException(status_code=400, detail=f"{k} must be at least 1.")
            val = str(num_i)
        else:
            val = sanitize_cell_text(val, 150)
        updates[k] = val

    if not updates:
        raise HTTPException(status_code=400, detail="No valid settings supplied.")

    try:
        out = await storage.execute_write(
            op_type="update_config",
            payload={"updates": updates},
            target_record="Storage_Config.xlsx",
            actor_user_id=current_user.user_id,
            activity_action="SETTINGS_UPDATED",
            activity_description=f"Updated system settings: {', '.join(updates.keys())}.",
        )
        return {"success": True, "operation_id": out["operation_id"], "updated": updates}
    except Exception as exc:
        raise handle_storage_error(exc)


class SeedDemoRequest(BaseModel):
    demo_password: str = Field(..., min_length=6, max_length=128)
    include_sample_tasks: bool = True
    include_md: bool = True
    md_username: str = Field(default="md", min_length=2, max_length=40)
    md_password: str = Field(default="", max_length=128)


@router.post("/seed-demo")
async def seed_demo_accounts(
    payload: SeedDemoRequest,
    request: Request,
    current_user: CurrentUser = Depends(require_admin),
):
    """Idempotently add 5 demo Managers + 5 demo Employees (+ optional MD account & 10 sample tasks) in ONE batched Drive write."""
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)
    cfg = await storage.get_config(use_cache=True)
    min_len = int(float(cfg.get("password_min_length", 8)))
    try:
        validate_password(payload.demo_password, min_length=min_len)
        if payload.include_md and payload.md_password:
            # Allow explicit Admin-chosen MD password (minimum 6 chars so choices like Md@123 work if desired)
            validate_password(payload.md_password, min_length=6)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    now = utc_now_iso()
    today = utc_now().date()
    pw_hash = hash_password(payload.demo_password)

    demo_managers = [
        ("EMP-DMGR01", "USR-DMGR01", "manager1", "Arjun Mehta", "manager1@demo.local", "+91-9000000101", "Operations", "Operations Manager"),
        ("EMP-DMGR02", "USR-DMGR02", "manager2", "Priya Nair", "manager2@demo.local", "+91-9000000102", "Engineering", "Engineering Manager"),
        ("EMP-DMGR03", "USR-DMGR03", "manager3", "Rahul Verma", "manager3@demo.local", "+91-9000000103", "Marketing", "Marketing Manager"),
        ("EMP-DMGR04", "USR-DMGR04", "manager4", "Sneha Iyer", "manager4@demo.local", "+91-9000000104", "Sales", "Sales Manager"),
        ("EMP-DMGR05", "USR-DMGR05", "manager5", "Vikram Rao", "manager5@demo.local", "+91-9000000105", "Finance", "Finance Manager"),
    ]
    demo_employees = [
        ("EMP-DEMP01", "USR-DEMP01", "employee1", "Ananya Sharma", "employee1@demo.local", "+91-9000000201", "Operations", "Operations Analyst", "EMP-DMGR01"),
        ("EMP-DEMP02", "USR-DEMP02", "employee2", "Karthik Reddy", "employee2@demo.local", "+91-9000000202", "Engineering", "Software Engineer", "EMP-DMGR02"),
        ("EMP-DEMP03", "USR-DEMP03", "employee3", "Meera Krishnan", "employee3@demo.local", "+91-9000000203", "Marketing", "Content Strategist", "EMP-DMGR03"),
        ("EMP-DEMP04", "USR-DEMP04", "employee4", "Rohan Kulkarni", "employee4@demo.local", "+91-9000000204", "Sales", "Account Executive", "EMP-DMGR04"),
        ("EMP-DEMP05", "USR-DEMP05", "employee5", "Divya Menon", "employee5@demo.local", "+91-9000000205", "Finance", "Financial Analyst", "EMP-DMGR05"),
    ]

    emp_rows = []
    usr_rows = []
    accounts_summary = []

    if payload.include_md:
        md_uname = payload.md_username.strip().lower() or "md"
        md_pw_hash = hash_password(payload.md_password) if payload.md_password else pw_hash
        emp_rows.append(
            {
                "Employee ID": "EMP-MD0001",
                "Full Name": "Managing Director",
                "Email": "md@hasper.local",
                "Phone": "",
                "Department": "Executive",
                "Designation": "Managing Director",
                "Manager ID": "",
                "Joining Date": today_iso(),
                "Account Status": "Active",
                "Created Date": now,
            }
        )
        usr_rows.append(
            {
                "User ID": "USR-MD0001",
                "Employee ID": "EMP-MD0001",
                "Username": md_uname,
                "Password Hash": md_pw_hash,
                "Role": "md",
                "Account Status": "Active",
                "Created Date": now,
                "Last Login": "",
                "Token Version": 1,
            }
        )
        accounts_summary.append({"username": md_uname, "role": "md", "name": "Managing Director", "department": "Executive", "manager": "—"})

    for eid, uid, uname, name, email, phone, dept, desig in demo_managers:
        emp_rows.append(
            {
                "Employee ID": eid,
                "Full Name": name,
                "Email": email,
                "Phone": phone,
                "Department": dept,
                "Designation": desig,
                "Manager ID": "",
                "Joining Date": today_iso(),
                "Account Status": "Active",
                "Created Date": now,
            }
        )
        usr_rows.append(
            {
                "User ID": uid,
                "Employee ID": eid,
                "Username": uname,
                "Password Hash": pw_hash,
                "Role": "manager",
                "Account Status": "Active",
                "Created Date": now,
                "Last Login": "",
                "Token Version": 1,
            }
        )
        accounts_summary.append({"username": uname, "role": "manager", "name": name, "department": dept, "manager": "—"})

    mgr_names = {m[0]: m[3] for m in demo_managers}
    for eid, uid, uname, name, email, phone, dept, desig, mid in demo_employees:
        emp_rows.append(
            {
                "Employee ID": eid,
                "Full Name": name,
                "Email": email,
                "Phone": phone,
                "Department": dept,
                "Designation": desig,
                "Manager ID": mid,
                "Joining Date": today_iso(),
                "Account Status": "Active",
                "Created Date": now,
            }
        )
        usr_rows.append(
            {
                "User ID": uid,
                "Employee ID": eid,
                "Username": uname,
                "Password Hash": pw_hash,
                "Role": "employee",
                "Account Status": "Active",
                "Created Date": now,
                "Last Login": "",
                "Token Version": 1,
            }
        )
        accounts_summary.append({"username": uname, "role": "employee", "name": name, "department": dept, "manager": mgr_names.get(mid, mid)})

    task_rows = []
    if payload.include_sample_tasks:
        sample_specs = [
            ("TSK-DEMO01", "Monthly Vendor Audit", "Review Q4 vendor SLAs and flag renewals.", "EMP-DEMP01", "EMP-DMGR01", "High", -2, 3, "In Progress", 65),
            ("TSK-DEMO02", "Update SOP Documentation", "Consolidate dispatch workflow checklists.", "EMP-DEMP01", "EMP-DMGR01", "Medium", -7, -1, "In Progress", 40),
            ("TSK-DEMO03", "Optimize Report Export Speed", "Profile Excel export generation and reduce memory usage.", "EMP-DEMP02", "EMP-DMGR02", "Critical", -3, 2, "In Progress", 75),
            ("TSK-DEMO04", "Automate Staging Smoke Checks", "Add API health check script for post-deploy verification.", "EMP-DEMP02", "EMP-DMGR02", "Low", -10, -2, "Completed", 100),
            ("TSK-DEMO05", "Launch Holiday Email Campaign", "Finalize copy, graphics, and segment lists.", "EMP-DEMP03", "EMP-DMGR03", "High", -1, 5, "In Progress", 50),
            ("TSK-DEMO06", "Social Calendar Review", "Draft next month's LinkedIn post schedule.", "EMP-DEMP03", "EMP-DMGR03", "Low", 0, 7, "Not Started", 0),
            ("TSK-DEMO07", "Enterprise Lead Follow-ups", "Reach out to 15 inbound enterprise inquiries.", "EMP-DEMP04", "EMP-DMGR04", "High", -4, 1, "On Hold", 30),
            ("TSK-DEMO08", "Prepare Client Pitch Deck", "Customize case studies for healthcare prospect.", "EMP-DEMP04", "EMP-DMGR04", "Medium", -6, -1, "Completed", 100),
            ("TSK-DEMO09", "Reconcile Travel Expenses", "Verify receipts and close monthly expense sheet.", "EMP-DEMP05", "EMP-DMGR05", "Medium", -2, 4, "In Progress", 55),
            ("TSK-DEMO10", "Budget Forecast Summary", "Prepare department variance report for leadership.", "EMP-DEMP05", "EMP-DMGR05", "Critical", -5, -2, "Not Started", 0),
        ]
        for tid, title, desc, eid, mid, prio, start_off, due_off, st, pct in sample_specs:
            task_rows.append(
                {
                    "Task ID": tid,
                    "Task Title": title,
                    "Description": desc,
                    "Assigned Employee ID": eid,
                    "Assigned Manager ID": mid,
                    "Priority": prio,
                    "Start Date": (today + timedelta(days=start_off)).isoformat(),
                    "Due Date": (today + timedelta(days=due_off)).isoformat(),
                    "Status": st,
                    "Completion Percentage": pct,
                    "Created Date": now,
                    "Updated Date": now,
                    "Employee Comments": "",
                    "Manager Comments": "",
                }
            )

    try:
        out = await storage.execute_write(
            op_type="seed_demo_data",
            payload={"employees": emp_rows, "users": usr_rows, "tasks": task_rows},
            target_record="DEMO_ACCOUNTS_BATCH",
            actor_user_id=current_user.user_id,
            activity_action="DEMO_ACCOUNTS_SEEDED",
            activity_description="Added demo accounts batch (5 managers, 5 employees) via Admin Console.",
        )
        return {
            "success": True,
            "operation_id": out["operation_id"],
            **out["result"],
            "accounts": accounts_summary,
        }
    except Exception as exc:
        raise handle_storage_error(exc)
