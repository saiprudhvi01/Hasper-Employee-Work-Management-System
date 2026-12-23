"""FastAPI authentication and role-based access control dependencies."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from backend.auth.security import decode_access_token

bearer_scheme = HTTPBearer(auto_error=False)


@dataclass
class CurrentUser:
    user_id: str
    employee_id: str
    username: str
    role: str
    full_name: str
    token_version: int = 1


async def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> CurrentUser:
    token: str | None = None
    if credentials and credentials.scheme.lower() == "bearer":
        token = credentials.credentials
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Please log in.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        payload = decode_access_token(token)
    except jwt.ExpiredSignatureError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Your session has expired. Please log in again.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    except jwt.InvalidTokenError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user = CurrentUser(
        user_id=str(payload.get("sub", "")),
        employee_id=str(payload.get("eid", "")),
        username=str(payload.get("usr", "")),
        role=str(payload.get("role", "")).lower(),
        full_name=str(payload.get("name", "")),
        token_version=int(payload.get("ver", 1)),
    )
    if not user.user_id or user.role not in ("admin", "md", "manager", "employee"):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid user claims.")

    # Verify the account is still active and token not revoked by logout/password reset
    storage = getattr(request.app.state, "storage", None)
    if storage is not None and storage.is_connected and storage.is_initialized:
        try:
            acct = await storage.get_user_by_id(user.user_id)
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Unable to verify session against Google Drive storage: {exc}",
            )
        if not acct:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Account no longer exists.")
        if str(acct.get("Account Status", "")).lower() != "active":
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Your account has been deactivated.")
        live_role = str(acct.get("Role", "")).lower()
        if live_role:
            user.role = live_role
        live_ver = int(acct.get("Token Version") or 1)
        if user.token_version != live_ver:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Session invalidated (logged out or password changed). Please log in again.",
            )

    return user


def require_roles(*allowed_roles: str) -> Callable[..., Any]:
    allowed = {r.lower() for r in allowed_roles}

    async def _checker(current_user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if current_user.role not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to perform this action.",
            )
        return current_user

    return _checker


require_admin = require_roles("admin")
require_md_or_admin = require_roles("admin", "md")
require_manager_or_admin = require_roles("admin", "md", "manager")
require_task_assigner = require_roles("admin", "manager")
