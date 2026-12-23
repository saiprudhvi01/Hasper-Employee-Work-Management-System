"""Authentication endpoints: login, logout, current profile, password change, reset request."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status

from backend.api.helpers import build_employee_name_map, ensure_storage_ready, handle_storage_error, serialize_employee
from backend.api.schemas import ChangePasswordRequest, ForgotPasswordRequest, LoginRequest
from backend.auth.deps import CurrentUser, get_current_user
from backend.auth.rate_limit import login_rate_limiter
from backend.auth.security import create_access_token, hash_password, verify_password
from backend.storage.engine import DriveExcelStorage
from backend.utils.datetime_utils import utc_now_iso
from backend.utils.validation import sanitize_cell_text, validate_password

router = APIRouter(prefix="/api/auth", tags=["Authentication"])


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


@router.post("/login")
async def login(payload: LoginRequest, request: Request):
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)

    ip = _client_ip(request)
    username = payload.username.strip().lower()
    allowed, retry_after = login_rate_limiter.check(ip, username)
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many failed login attempts. Please wait {retry_after} seconds before trying again.",
            headers={"Retry-After": str(retry_after)},
        )

    try:
        user_row = await storage.get_user_by_username(username)
    except Exception as exc:
        raise handle_storage_error(exc)

    if not user_row or not verify_password(payload.password, str(user_row.get("Password Hash", ""))):
        login_rate_limiter.record_failure(ip, username)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid username or password.")

    if str(user_row.get("Account Status", "")).strip().lower() != "active":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your account is inactive. Contact your administrator.",
        )

    login_rate_limiter.clear(ip, username)
    emp_id = str(user_row.get("Employee ID", "")).strip()
    user_id = str(user_row.get("User ID", "")).strip()
    role = str(user_row.get("Role", "employee")).strip().lower()
    token_ver = int(user_row.get("Token Version") or 1)

    emp = await storage.get_employee_by_id(emp_id)
    full_name = str(emp.get("Full Name", username)) if emp else username

    # Record last login through the single-writer queue (lightweight — skips heavy journal row)
    try:
        await storage.execute_write(
            op_type="record_login",
            payload={"user_id": user_id, "last_login": utc_now_iso()},
            target_record=user_id,
            actor_user_id=user_id,
            activity_action="USER_LOGIN",
            activity_description=f"User '{username}' ({role}) logged in.",
            skip_journal=True,
        )
    except Exception:
        # Non-fatal if login timestamp update fails transiently while auth succeeded
        pass

    token_bundle = create_access_token(
        user_id=user_id,
        employee_id=emp_id,
        username=username,
        role=role,
        full_name=full_name,
        token_version=token_ver,
    )
    return {
        **token_bundle,
        "user": {
            "user_id": user_id,
            "employee_id": emp_id,
            "username": username,
            "full_name": full_name,
            "role": role,
            "department": str(emp.get("Department", "")) if emp else "",
            "designation": str(emp.get("Designation", "")) if emp else "",
            "email": str(emp.get("Email", "")) if emp else "",
        },
    }


@router.post("/logout")
async def logout(request: Request, current_user: CurrentUser = Depends(get_current_user)):
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)
    try:
        await storage.execute_write(
            op_type="revoke_sessions",
            payload={"user_id": current_user.user_id},
            target_record=current_user.user_id,
            actor_user_id=current_user.user_id,
            activity_action="USER_LOGOUT",
            activity_description=f"User '{current_user.username}' logged out (session invalidated).",
            skip_journal=True,
        )
    except Exception as exc:
        raise handle_storage_error(exc)
    return {"success": True, "message": "Logged out successfully."}


@router.get("/me")
async def me(request: Request, current_user: CurrentUser = Depends(get_current_user)):
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)
    employees = await storage.get_employees(use_cache=True)
    name_map = build_employee_name_map(employees)
    emp = next((e for e in employees if str(e.get("Employee ID", "")).strip() == current_user.employee_id), None)
    user_row = await storage.get_user_by_id(current_user.user_id)
    cfg = await storage.get_config(use_cache=True)
    return {
        "user": {
            "user_id": current_user.user_id,
            "employee_id": current_user.employee_id,
            "username": current_user.username,
            "role": current_user.role,
            "full_name": current_user.full_name,
            "last_login": str((user_row or {}).get("Last Login", "")),
        },
        "profile": serialize_employee(emp, name_map) if emp else None,
        "organization_name": cfg.get("organization_name", "Employee Work Management"),
    }


@router.post("/change-password")
async def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),
):
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)
    cfg = await storage.get_config(use_cache=True)
    min_len = int(float(cfg.get("password_min_length", 8)))

    try:
        validate_password(payload.new_password, min_length=min_len)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    user_row = await storage.get_user_by_id(current_user.user_id)
    if not user_row or not verify_password(payload.current_password, str(user_row.get("Password Hash", ""))):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Current password is incorrect.")

    try:
        await storage.execute_write(
            op_type="reset_password",
            payload={"user_id": current_user.user_id, "password_hash": hash_password(payload.new_password)},
            target_record=current_user.user_id,
            actor_user_id=current_user.user_id,
            activity_action="PASSWORD_CHANGED",
            activity_description=f"User '{current_user.username}' changed their password.",
        )
    except Exception as exc:
        raise handle_storage_error(exc)
    return {
        "success": True,
        "message": "Password changed successfully. Please log in again with your new password.",
    }


@router.post("/forgot-password-request")
async def forgot_password_request(payload: ForgotPasswordRequest, request: Request):
    storage: DriveExcelStorage = request.app.state.storage
    ensure_storage_ready(storage)
    # Generic response prevents username enumeration
    uname = sanitize_cell_text(payload.username.strip().lower(), 60)
    note = sanitize_cell_text(payload.note.strip(), 300)
    ip = _client_ip(request)
    allowed, _ = login_rate_limiter.check(ip, f"reset:{uname}")
    if not allowed:
        raise HTTPException(status_code=429, detail="Too many requests. Please try again later.")
    try:
        await storage.append_activity_log(
            "SELF_SERVICE",
            "PASSWORD_RESET_REQUESTED",
            f"Password reset requested for username '{uname}'. Note: {note or 'N/A'}",
        )
    except Exception:
        pass
    return {
        "success": True,
        "message": "If this username exists, your request has been logged for the Administrator to reset your password.",
    }
