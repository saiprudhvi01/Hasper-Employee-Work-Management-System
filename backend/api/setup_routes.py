"""First-time Google OAuth setup, Drive folder creation, and initial Admin creation.

Security invariants:
- No hardcoded default admin password.
- /api/setup/create-admin permanently locks (HTTP 403) once any user exists in Users sheet.
- OAuth secrets and refresh tokens are never persisted to local disk or returned to public endpoints.
"""

from __future__ import annotations

import html
import logging

from fastapi import APIRouter, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse

from backend.api.helpers import handle_storage_error
from backend.api.schemas import InitialAdminSetupRequest
from backend.auth.security import hash_password
from backend.config import get_settings
from backend.drive.client import DriveAuthError, GoogleDriveClient
from backend.drive.oauth import (
    build_oauth_redirect_hint,
    consume_oauth_state,
    create_authorization_url,
    exchange_code_for_tokens,
)
from backend.recovery.manager import RecoveryManager
from backend.storage.engine import DriveExcelStorage
from backend.utils.datetime_utils import today_iso, utc_now_iso
from backend.utils.ids import new_employee_id, new_user_id
from backend.utils.validation import sanitize_cell_text, validate_email, validate_password, validate_username

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/setup", tags=["Setup"])


def _verify_setup_token(provided: str) -> None:
    expected = get_settings().setup_token
    if expected and expected != "replace-with-a-random-setup-token":
        if provided != expected:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Invalid setup token. Provide the SETUP_TOKEN configured in your backend environment variables.",
            )


@router.get("/status")
async def setup_status(request: Request):
    settings = get_settings()
    storage: DriveExcelStorage = request.app.state.storage
    admin_exists = False
    user_count = 0
    drive_error = ""
    account_email = ""

    if storage.is_connected:
        if not storage.is_initialized:
            try:
                await storage.try_discover_existing()
            except DriveAuthError as exc:
                drive_error = str(exc)
            except Exception as exc:
                drive_error = str(exc)
        if storage.is_initialized:
            try:
                user_count = await storage.count_users()
                admin_exists = user_count > 0
                quota = await storage.get_storage_quota(refresh=False)
                account_email = quota.get("account_email", "")
            except Exception as exc:
                drive_error = str(exc)

    return {
        "oauth_client_configured": settings.google_oauth_configured,
        "refresh_token_configured": storage.is_connected,
        "redirect_uri": build_oauth_redirect_hint(),
        "drive_initialized": storage.is_initialized,
        "root_folder_id": storage.folders.get("root", ""),
        "active_workbook": storage.active_workbook_name,
        "account_email": account_email,
        "admin_exists": admin_exists,
        "setup_complete": bool(storage.is_connected and storage.is_initialized and admin_exists),
        "setup_token_required": bool(settings.setup_token and settings.setup_token != "replace-with-a-random-setup-token"),
        "drive_error": drive_error,
        "jwt_secret_configured": settings.jwt_secret_is_configured,
    }


@router.get("/oauth/start")
async def oauth_start(request: Request, setup_token: str = Query(default="")):
    settings = get_settings()
    storage: DriveExcelStorage = request.app.state.storage

    # Allow reconnecting if Drive auth failed/missing, or initial setup with setup token
    if storage.is_initialized:
        _verify_setup_token(setup_token)
    else:
        _verify_setup_token(setup_token)

    if not settings.google_oauth_configured:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET are not set in backend environment variables.",
        )
    try:
        return create_authorization_url()
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc))


@router.get("/oauth/callback", response_class=HTMLResponse)
async def oauth_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    if error:
        return HTMLResponse(
            status_code=400,
            content=f"<html><body style='font-family:sans-serif;padding:40px;max-width:680px;margin:auto'>"
            f"<h2>Google Authorization Cancelled or Failed</h2><p>{html.escape(error)}</p>"
            f"<p>Return to the Setup Wizard to try again.</p></body></html>",
        )
    valid_state, code_verifier = consume_oauth_state(state) if (code and state) else (False, None)
    if not code or not state or not valid_state:
        return HTMLResponse(
            status_code=400,
            content="<html><body style='font-family:sans-serif;padding:40px;max-width:680px;margin:auto'>"
            "<h2>Invalid or Expired OAuth State</h2><p>Please restart the authorization flow from the Setup Wizard.</p></body></html>",
        )

    try:
        tokens = exchange_code_for_tokens(code, code_verifier=code_verifier)
    except Exception as exc:
        logger.exception("OAuth token exchange failed")
        return HTMLResponse(
            status_code=400,
            content=f"<html><body style='font-family:sans-serif;padding:40px;max-width:680px;margin:auto'>"
            f"<h2>Token Exchange Failed</h2><p>{html.escape(str(exc))}</p></body></html>",
        )

    refresh_token = tokens.get("refresh_token", "")
    if not refresh_token:
        return HTMLResponse(
            status_code=400,
            content="<html><body style='font-family:sans-serif;padding:40px;max-width:680px;margin:auto'>"
            "<h2>No Refresh Token Returned</h2>"
            "<p>Google did not return a refresh token. Go to your Google Account &rarr; Security &rarr; Third-party apps, "
            "remove access for this app, and authorize again so Google issues a fresh offline refresh token.</p></body></html>",
        )

    # Set refresh token IN MEMORY only for the active process (never written to local disk!)
    storage: DriveExcelStorage = request.app.state.storage
    if isinstance(storage.drive, GoogleDriveClient):
        storage.drive.set_refresh_token(refresh_token)
    storage.reset_discovery_state()
    try:
        await storage.try_discover_existing()
        if storage.is_initialized:
            await RecoveryManager(storage).run_startup_recovery()
    except Exception as exc:
        logger.warning("Post-OAuth discovery warning: %s", exc)

    escaped_token = html.escape(refresh_token)
    # Use same-origin /setup.html for single-service deployment; fall back to explicit FRONTEND_ORIGINS only if configured for production split hosting
    explicit_origins = [
        o for o in get_settings().frontend_origins
        if o and "localhost" not in o and "127.0.0.1" not in o and "your-frontend" not in o
    ]
    if explicit_origins:
        back_url = html.escape(explicit_origins[0].rstrip("/") + "/setup.html")
    else:
        back_url = "/setup.html"

    return HTMLResponse(
        content=f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Google Drive Connected</title>
<style>
  body {{ font-family: Inter, system-ui, -apple-system, sans-serif; background:#f8fafc; color:#0f172a; margin:0; padding:40px 16px; }}
  .card {{ max-width:680px; margin:0 auto; background:#fff; border:1px solid #e2e8f0; border-radius:12px; padding:32px; box-shadow:0 4px 20px rgba(15,23,42,.06); }}
  .badge {{ display:inline-block; background:#dcfce7; color:#166534; padding:4px 12px; border-radius:999px; font-size:13px; font-weight:600; margin-bottom:12px; }}
  h1 {{ font-size:22px; margin:0 0 8px; }}
  p {{ color:#475569; line-height:1.6; font-size:14px; }}
  .token-box {{ background:#0f172a; color:#e2e8f0; padding:14px; border-radius:8px; font-family:monospace; font-size:12px; word-break:break-all; margin:16px 0; user-select:all; }}
  .warn {{ background:#fef3c7; border:1px solid #fde68a; color:#92400e; padding:12px 14px; border-radius:8px; font-size:13px; margin:16px 0; line-height:1.5; }}
  .btn {{ display:inline-block; background:#2563eb; color:#fff; text-decoration:none; padding:10px 18px; border-radius:8px; font-weight:600; font-size:14px; border:0; cursor:pointer; margin-right:8px; }}
  .btn-secondary {{ background:#e2e8f0; color:#0f172a; }}
</style>
</head>
<body>
<div class="card">
  <span class="badge">Connected in Memory</span>
  <h1>Google Drive Authorized Successfully</h1>
  <p>Your backend is now connected to your personal Google Drive for this running session. Because Render's free filesystem is not persistent, copy the refresh token below into your Render backend environment variables right now:</p>
  <p><strong>Environment Variable Name:</strong> <code>GOOGLE_REFRESH_TOKEN</code></p>
  <div class="token-box" id="tok">{escaped_token}</div>
  <button class="btn btn-secondary" onclick="navigator.clipboard.writeText(document.getElementById('tok').innerText);this.innerText='Copied!'">Copy Token</button>
  <a class="btn" href="{back_url}">Continue to Setup Wizard</a>
  <div class="warn">
    <strong>Important Security &amp; Expiration Note:</strong><br>
    &bull; Never share this token publicly or commit it to GitHub.<br>
    &bull; Paste it ONLY in Render &rarr; Your Backend Service &rarr; Environment &rarr; <code>GOOGLE_REFRESH_TOKEN</code>.<br>
    &bull; If your Google Cloud OAuth consent screen is in <strong>Testing</strong> mode, refresh tokens expire after <strong>7 days</strong>. Publish the app to Production (you can still use it personally) to avoid weekly expiration.
  </div>
</div>
</body>
</html>"""
    )


@router.post("/initialize-drive")
async def initialize_drive(request: Request, setup_token: str = Query(default="")):
    storage: DriveExcelStorage = request.app.state.storage
    if not storage.is_connected:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Connect your Google account first before initializing folders.",
        )
    if not storage.is_initialized:
        _verify_setup_token(setup_token)
    try:
        res = await storage.initialize_structure()
        return {
            "success": True,
            "message": "Google Drive folders and Excel workbooks are ready.",
            **res,
            "tip": (
                f"Optional: Set DRIVE_ROOT_FOLDER_ID={res['root_folder_id']} in Render environment variables "
                "for faster cold-start discovery."
            ),
        }
    except Exception as exc:
        raise handle_storage_error(exc)


@router.post("/create-admin")
async def create_initial_admin(payload: InitialAdminSetupRequest, request: Request):
    storage: DriveExcelStorage = request.app.state.storage
    if not storage.is_connected or not storage.is_initialized:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Connect Google Drive and initialize folders first.",
        )

    # Permanently lock once ANY user exists
    existing_count = await storage.count_users()
    if existing_count > 0:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Initial administrator setup has already been completed and is now locked.",
        )

    _verify_setup_token(payload.setup_token)

    try:
        email = validate_email(payload.email)
        username = validate_username(payload.username)
        password = validate_password(payload.password, min_length=8)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    now = utc_now_iso()
    emp_id = new_employee_id()
    usr_id = new_user_id()
    emp_row = {
        "Employee ID": emp_id,
        "Full Name": sanitize_cell_text(payload.full_name, 120),
        "Email": email,
        "Phone": sanitize_cell_text(payload.phone, 40),
        "Department": "Administration",
        "Designation": "System Administrator",
        "Manager ID": "",
        "Joining Date": today_iso(),
        "Account Status": "Active",
        "Created Date": now,
    }
    usr_row = {
        "User ID": usr_id,
        "Employee ID": emp_id,
        "Username": username,
        "Password Hash": hash_password(password),
        "Role": "admin",
        "Account Status": "Active",
        "Created Date": now,
        "Last Login": "",
        "Token Version": 1,
    }

    try:
        if payload.organization_name.strip():
            await storage.execute_write(
                op_type="update_config",
                payload={"updates": {"organization_name": sanitize_cell_text(payload.organization_name, 120)}},
                target_record="organization_name",
                actor_user_id=usr_id,
            )

        out = await storage.execute_write(
            op_type="create_user",
            payload={"employee": emp_row, "user": usr_row},
            target_record=usr_id,
            actor_user_id=usr_id,
            activity_action="INITIAL_ADMIN_CREATED",
            activity_description=f"Initial administrator account '{username}' created during setup.",
        )
        return {
            "success": True,
            "message": "Administrator account created successfully. You can now log in.",
            "operation_id": out["operation_id"],
            "admin": {
                "user_id": usr_id,
                "employee_id": emp_id,
                "username": username,
                "full_name": payload.full_name.strip(),
                "role": "admin",
            },
        }
    except Exception as exc:
        raise handle_storage_error(exc)
