"""Pydantic request schemas for all API endpoints."""

from __future__ import annotations

from typing import Dict, Optional

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=60)
    password: str = Field(..., min_length=1, max_length=128)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=128)
    new_password: str = Field(..., min_length=8, max_length=128)


class ForgotPasswordRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=60)
    note: str = Field(default="", max_length=300)


class InitialAdminSetupRequest(BaseModel):
    setup_token: str = Field(default="")
    full_name: str = Field(..., min_length=2, max_length=120)
    email: str = Field(..., min_length=5, max_length=160)
    phone: str = Field(default="", max_length=40)
    username: str = Field(..., min_length=3, max_length=40)
    password: str = Field(..., min_length=8, max_length=128)
    organization_name: str = Field(default="", max_length=120)


class EmployeeCreateRequest(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=120)
    email: str = Field(..., min_length=5, max_length=160)
    phone: str = Field(default="", max_length=40)
    department: str = Field(..., min_length=1, max_length=80)
    designation: str = Field(..., min_length=1, max_length=80)
    manager_id: str = Field(default="", max_length=40)
    joining_date: str = Field(default="", max_length=20)
    # Optionally create login account immediately
    create_account: bool = False
    username: str = Field(default="", max_length=40)
    password: str = Field(default="", max_length=128)
    role: str = Field(default="employee")


class EmployeeUpdateRequest(BaseModel):
    full_name: Optional[str] = Field(default=None, min_length=2, max_length=120)
    email: Optional[str] = Field(default=None, min_length=5, max_length=160)
    phone: Optional[str] = Field(default=None, max_length=40)
    department: Optional[str] = Field(default=None, min_length=1, max_length=80)
    designation: Optional[str] = Field(default=None, min_length=1, max_length=80)
    manager_id: Optional[str] = Field(default=None, max_length=40)
    joining_date: Optional[str] = Field(default=None, max_length=20)


class EmployeeStatusRequest(BaseModel):
    account_status: str = Field(..., description="Active or Inactive")


class UserCreateRequest(BaseModel):
    employee_id: str = Field(..., min_length=3, max_length=40)
    username: str = Field(..., min_length=3, max_length=40)
    password: str = Field(..., min_length=8, max_length=128)
    role: str = Field(default="employee")


class UserUpdateRequest(BaseModel):
    role: Optional[str] = None
    account_status: Optional[str] = None


class ResetPasswordRequest(BaseModel):
    new_password: str = Field(..., min_length=8, max_length=128)


class TaskCreateRequest(BaseModel):
    task_title: str = Field(..., min_length=2, max_length=180)
    description: str = Field(default="", max_length=2000)
    assigned_employee_id: str = Field(..., min_length=3, max_length=40)
    assigned_manager_id: str = Field(default="", max_length=40)
    priority: str = Field(default="Medium")
    start_date: str = Field(default="", max_length=20)
    due_date: str = Field(..., min_length=8, max_length=20)
    idempotency_key: str = Field(default="", max_length=80)


class TaskAdminUpdateRequest(BaseModel):
    task_title: Optional[str] = Field(default=None, min_length=2, max_length=180)
    description: Optional[str] = Field(default=None, max_length=2000)
    assigned_employee_id: Optional[str] = None
    assigned_manager_id: Optional[str] = None
    priority: Optional[str] = None
    start_date: Optional[str] = None
    due_date: Optional[str] = None
    status: Optional[str] = None
    completion_percentage: Optional[int] = Field(default=None, ge=0, le=100)
    manager_comment: str = Field(default="", max_length=1500)


class TaskProgressRequest(BaseModel):
    status: str = Field(..., min_length=2, max_length=40)
    completion_percentage: int = Field(..., ge=0, le=100)
    comment: str = Field(default="", max_length=1500)
    idempotency_key: str = Field(default="", max_length=80)


class TaskCommentRequest(BaseModel):
    comment: str = Field(..., min_length=1, max_length=1500)


class SettingsUpdateRequest(BaseModel):
    settings: Dict[str, str]


class RotateRequest(BaseModel):
    reason: str = Field(default="Manual rotation requested by administrator", max_length=200)
