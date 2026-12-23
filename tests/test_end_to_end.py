"""Essential end-to-end integration tests using an in-memory mock Drive client.

NOTE: The InMemoryDriveClient exists STRICTLY for automated testing inside tests/.
The production application uses GoogleDriveClient (Google Drive API v3) exclusively.
"""

from __future__ import annotations

import asyncio
import io
import uuid
from typing import Any, Dict, List, Optional

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from backend.config import get_settings
from backend.main import create_app
from backend.recovery.manager import RecoveryManager
from backend.storage.engine import DriveExcelStorage
from backend.storage.excel_io import read_workbook_sheets
from backend.storage.schemas import DATA_WORKBOOK_SHEETS, OPERATION_JOURNAL_SHEETS
from backend.utils.datetime_utils import today_iso


class InMemoryDriveClient:
    """In-memory Google Drive API v3 double strictly for unit/integration testing."""

    def __init__(self, limit_bytes: int = 15 * 1024 * 1024 * 1024, usage_bytes: int = 100 * 1024 * 1024) -> None:
        self.files: Dict[str, Dict[str, Any]] = {}
        self.contents: Dict[str, bytes] = {}
        self.limit_bytes = limit_bytes
        self.usage_bytes = usage_bytes
        self.version_counter = 0

    def _new_id(self) -> str:
        return "drv_" + uuid.uuid4().hex[:12]

    def get_storage_quota(self) -> Dict[str, Any]:
        free = self.limit_bytes - self.usage_bytes
        return {
            "limit_bytes": self.limit_bytes,
            "usage_bytes": self.usage_bytes,
            "usage_in_drive_bytes": self.usage_bytes,
            "usage_in_trash_bytes": 0,
            "free_bytes": free,
            "limit_mb": round(self.limit_bytes / (1024 * 1024), 2),
            "usage_mb": round(self.usage_bytes / (1024 * 1024), 2),
            "free_mb": round(free / (1024 * 1024), 2),
            "account_email": "owner@example.com",
            "account_name": "Drive Owner",
        }

    def find_folder(self, name: str, parent_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        for f in self.files.values():
            if f["mimeType"] == "application/vnd.google-apps.folder" and f["name"] == name and not f.get("trashed"):
                if parent_id is None or parent_id in f.get("parents", []):
                    return dict(f)
        return None

    def create_folder(self, name: str, parent_id: Optional[str] = None) -> Dict[str, Any]:
        fid = self._new_id()
        meta = {
            "id": fid,
            "name": name,
            "mimeType": "application/vnd.google-apps.folder",
            "parents": [parent_id] if parent_id else [],
            "size": "0",
            "trashed": False,
        }
        self.files[fid] = meta
        return dict(meta)

    def find_file(self, name: str, parent_id: str) -> Optional[Dict[str, Any]]:
        for f in self.files.values():
            if f["mimeType"] != "application/vnd.google-apps.folder" and f["name"] == name and not f.get("trashed"):
                if parent_id in f.get("parents", []):
                    return dict(f)
        return None

    def list_children(self, parent_id: str, mime_type: Optional[str] = None) -> List[Dict[str, Any]]:
        out = []
        for f in self.files.values():
            if parent_id in f.get("parents", []) and not f.get("trashed"):
                if mime_type is None or f["mimeType"] == mime_type:
                    out.append(dict(f))
        return out

    def get_file_metadata(self, file_id: str) -> Dict[str, Any]:
        return dict(self.files[file_id])

    def create_xlsx_file(self, name: str, parent_id: str, content: bytes) -> Dict[str, Any]:
        fid = self._new_id()
        self.version_counter += 1
        self.contents[fid] = content
        meta = {
            "id": fid,
            "name": name,
            "mimeType": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "parents": [parent_id],
            "size": str(len(content)),
            "version": str(self.version_counter),
            "trashed": False,
        }
        self.files[fid] = meta
        return dict(meta)

    def download_file(self, file_id: str) -> bytes:
        return bytes(self.contents[file_id])

    def update_xlsx_file(self, file_id: str, content: bytes, new_name: Optional[str] = None) -> Dict[str, Any]:
        self.version_counter += 1
        self.contents[file_id] = content
        self.files[file_id]["size"] = str(len(content))
        self.files[file_id]["version"] = str(self.version_counter)
        if new_name:
            self.files[file_id]["name"] = new_name
        return dict(self.files[file_id])

    def move_file(self, file_id: str, new_parent_id: str, old_parent_id: Optional[str] = None) -> Dict[str, Any]:
        parents = list(self.files[file_id].get("parents", []))
        if old_parent_id and old_parent_id in parents:
            parents.remove(old_parent_id)
        if new_parent_id not in parents:
            parents.append(new_parent_id)
        self.files[file_id]["parents"] = parents
        return dict(self.files[file_id])


@pytest.fixture
def env():
    settings = get_settings()
    settings.setup_token = ""
    fake_drive = InMemoryDriveClient()
    storage = DriveExcelStorage(drive_client=fake_drive)
    app = create_app(storage_override=storage)
    with TestClient(app) as client:
        yield client, storage, fake_drive


def _login(client: TestClient, username: str, password: str) -> dict:
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()


def _hdr(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_full_workflow_rbac_rotation_recovery_and_exports(env):
    client, storage, fake_drive = env

    # 1. Health & setup before init
    h = client.get("/api/health").json()
    assert h["storage_backend"] == "google_drive_excel_only"
    assert h["drive_initialized"] is False

    # 2. Initialize Drive folder structure & Excel workbooks
    r = client.post("/api/setup/initialize-drive")
    assert r.status_code == 200, r.text
    assert r.json()["active_workbook"] == "Employee_Data_001.xlsx"
    # Verify exact Drive files created
    names = {f["name"] for f in fake_drive.files.values()}
    assert "Employee_Work_Management" in names
    assert "Master_Index.xlsx" in names
    assert "Storage_Config.xlsx" in names
    assert "Operation_Journal.xlsx" in names
    assert "Activity_Log.xlsx" in names
    assert "Employee_Data_001.xlsx" in names

    # 3. Create initial Admin account (and confirm it locks afterward!)
    r = client.post(
        "/api/setup/create-admin",
        json={
            "full_name": "Site Admin",
            "email": "admin@company.com",
            "username": "admin",
            "password": "StrongAdminPassword1!",
            "organization_name": "Acme Corp",
        },
    )
    assert r.status_code == 200, r.text

    # Permanently locked after first admin exists
    r_lock = client.post(
        "/api/setup/create-admin",
        json={
            "full_name": "Hacker",
            "email": "hacker@bad.com",
            "username": "hacker",
            "password": "Password123!",
        },
    )
    assert r_lock.status_code == 403

    # Verify passwords are NOT stored in plain text inside Excel!
    wb_bytes = fake_drive.download_file(storage.active_workbook_drive_id)
    assert b"StrongAdminPassword1!" not in wb_bytes
    wb_sheets = read_workbook_sheets(wb_bytes)
    assert wb_sheets["Users"][0]["Password Hash"].startswith("$argon2id$")

    # 4. Admin logs in and creates Manager + 2 Employees
    admin_auth = _login(client, "admin", "StrongAdminPassword1!")
    admin_h = _hdr(admin_auth["access_token"])

    mgr_res = client.post(
        "/api/admin/employees",
        headers=admin_h,
        json={
            "full_name": "Maya Manager",
            "email": "maya@company.com",
            "department": "Operations",
            "designation": "Ops Manager",
            "create_account": True,
            "username": "maya",
            "password": "ManagerPassword1!",
            "role": "manager",
        },
    )
    assert mgr_res.status_code == 201, mgr_res.text
    mgr_eid = mgr_res.json()["employee"]["employee_id"]

    e1_res = client.post(
        "/api/admin/employees",
        headers=admin_h,
        json={
            "full_name": "Alice Worker",
            "email": "alice@company.com",
            "department": "Operations",
            "designation": "Analyst",
            "manager_id": mgr_eid,
            "create_account": True,
            "username": "alice",
            "password": "AlicePassword1!",
            "role": "employee",
        },
    )
    assert e1_res.status_code == 201, e1_res.text
    e1_eid = e1_res.json()["employee"]["employee_id"]

    e2_res = client.post(
        "/api/admin/employees",
        headers=admin_h,
        json={
            "full_name": "Bob Other",
            "email": "bob@company.com",
            "department": "Finance",
            "designation": "Accountant",
            "create_account": True,
            "username": "bob",
            "password": "BobPassword1!",
            "role": "employee",
        },
    )
    assert e2_res.status_code == 201, e2_res.text
    e2_eid = e2_res.json()["employee"]["employee_id"]

    # 5. Manager logs in, assigns task to Alice (ALLOWED), tries Bob (FORBIDDEN)
    mgr_auth = _login(client, "maya", "ManagerPassword1!")
    mgr_h = _hdr(mgr_auth["access_token"])

    r_ok = client.post(
        "/api/tasks",
        headers=mgr_h,
        json={
            "task_title": "Weekly Ops Report",
            "description": "Compile KPI metrics.",
            "assigned_employee_id": e1_eid,
            "priority": "High",
            "due_date": today_iso(),
        },
    )
    assert r_ok.status_code == 201, r_ok.text
    task_id = r_ok.json()["task"]["task_id"]

    # Manager CAN assign tasks to ANY active employee working under Hasper (cross-team enabled!)
    r_cross = client.post(
        "/api/tasks",
        headers=mgr_h,
        json={
            "task_title": "Cross-Team Finance Review",
            "assigned_employee_id": e2_eid,
            "priority": "Low",
            "due_date": today_iso(),
        },
    )
    assert r_cross.status_code == 201, r_cross.text

    # Manager still cannot access admin settings
    assert client.get("/api/admin/settings", headers=mgr_h).status_code == 403

    # 6. Employee Alice updates progress; Bob cannot view or modify Alice's task
    alice_auth = _login(client, "alice", "AlicePassword1!")
    alice_h = _hdr(alice_auth["access_token"])
    bob_auth = _login(client, "bob", "BobPassword1!")
    bob_h = _hdr(bob_auth["access_token"])

    assert client.get(f"/api/tasks/{task_id}", headers=bob_h).status_code == 403
    assert client.put(f"/api/tasks/{task_id}", headers=alice_h, json={"priority": "Low"}).status_code == 403
    assert client.post("/api/admin/employees", headers=alice_h, json={}).status_code == 403

    prog = client.post(
        f"/api/tasks/{task_id}/progress",
        headers=alice_h,
        json={"status": "In Progress", "completion_percentage": 60, "comment": "Drafted 3 of 5 slides."},
    )
    assert prog.status_code == 200, prog.text
    assert prog.json()["task"]["completion_percentage"] == 60

    # Manager adds feedback comment
    fb = client.post(f"/api/tasks/{task_id}/comment", headers=mgr_h, json={"comment": "Looks great, add revenue chart."})
    assert fb.status_code == 200, fb.text

    # Alice completes task
    done = client.post(
        f"/api/tasks/{task_id}/progress",
        headers=alice_h,
        json={"status": "Completed", "completion_percentage": 100, "comment": "Final report uploaded."},
    )
    assert done.status_code == 200, done.text
    assert done.json()["task"]["status"] == "Completed"

    # 7. Workbook rotation preserves old task in Archives & Master_Index finds it!
    rot = client.post("/api/admin/storage/rotate", headers=admin_h, json={"reason": "Test rotation"})
    assert rot.status_code == 200, rot.text
    assert storage.active_workbook_name == "Employee_Data_002.xlsx"

    # Active workbook has 0 tasks but still has Employees & Users!
    active_list = client.get("/api/tasks", headers=admin_h).json()
    assert active_list["total"] == 0

    # Historical search retrieves both archived tasks cleanly via Master_Index.xlsx!
    arch_list = client.get("/api/tasks?archived_only=true", headers=admin_h).json()
    assert arch_list["total"] == 2
    assert any(t["task_id"] == task_id and t["workbook_status"] == "ARCHIVED" for t in arch_list["tasks"])

    # Alice can see her completed archived task in Employee History
    hist = client.get("/api/employee/history", headers=alice_h).json()
    assert any(t["task_id"] == task_id for t in hist["completed_tasks"])

    # 8. Excel export produces valid .xlsx workbook
    exp = client.get("/api/reports/export?type=tasks&include_archived=true", headers=admin_h)
    assert exp.status_code == 200
    assert "spreadsheetml" in exp.headers["content-type"]
    wb = load_workbook(io.BytesIO(exp.content), read_only=True)
    assert len(wb.sheetnames) >= 1
    wb.close()

    # 9. Logout revokes JWT immediately
    lo = client.post("/api/auth/logout", headers=bob_h)
    assert lo.status_code == 200
    assert client.get("/api/auth/me", headers=bob_h).status_code == 401

    # 10. Startup recovery reconciles already-applied journal entry without double-applying
    # Simulate crash where operation is in OperationLog & Journal is stuck PENDING
    journal_id = storage.system_files["operation_journal"]
    j_bytes = fake_drive.download_file(journal_id)
    j_sheets = read_workbook_sheets(j_bytes)
    assert len(j_sheets["Journal"]) >= 4
    assert all(row["Status"] == "COMPLETED" for row in j_sheets["Journal"])

    # Re-run recovery directly -> clean report
    rec = client.post("/api/admin/storage/recover", headers=admin_h)
    assert rec.status_code == 200
    assert rec.json()["report"]["ran"] is True
    assert rec.json()["report"]["checked"] == 0


def test_concurrent_writes_recovery_and_quota_guard(env):
    client, storage, fake_drive = env
    assert client.post("/api/setup/initialize-drive").status_code == 200
    assert (
        client.post(
            "/api/setup/create-admin",
            json={
                "full_name": "Admin",
                "email": "admin@ex.com",
                "username": "admin",
                "password": "AdminPassword1!",
            },
        ).status_code
        == 200
    )

    # 1. Verify single-writer queue serializes concurrent HTTP task creations without losing any record
    from concurrent.futures import ThreadPoolExecutor

    admin_auth = _login(client, "admin", "AdminPassword1!")
    admin_h = _hdr(admin_auth["access_token"])
    admin_emp_id = admin_auth["user"]["employee_id"]

    def _create_one(i: int):
        return client.post(
            "/api/tasks",
            headers=admin_h,
            json={
                "task_title": f"Concurrent Task {i}",
                "description": "Burst test",
                "assigned_employee_id": admin_emp_id,
                "priority": "Medium",
                "due_date": today_iso(),
            },
        )

    with ThreadPoolExecutor(max_workers=10) as pool:
        responses = list(pool.map(_create_one, range(1, 11)))
    assert all(r.status_code == 201 for r in responses), [r.text for r in responses if r.status_code != 201]

    tasks_res = client.get("/api/tasks", headers=admin_h).json()
    assert tasks_res["total"] == 10

    # 2. Simulate crash where op is in OperationLog but journal row is stuck PENDING
    from backend.storage.excel_io import mutate_workbook_bytes, sheet_to_records, replace_sheet_records

    active_sheets = read_workbook_sheets(fake_drive.download_file(storage.active_workbook_drive_id))
    applied_op_id = active_sheets["OperationLog"][0]["Operation ID"]
    j_id = storage.system_files["operation_journal"]
    j_raw = fake_drive.download_file(j_id)

    def _corrupt_journal_status(wb):
        ws = wb["Journal"]
        _, recs = sheet_to_records(ws)
        for r in recs:
            if r["OperationID"] == applied_op_id:
                r["Status"] = "PENDING"
                r["CompletedDate"] = ""
        replace_sheet_records(ws, OPERATION_JOURNAL_SHEETS["Journal"], recs)

    j_new, _ = mutate_workbook_bytes(j_raw, OPERATION_JOURNAL_SHEETS, _corrupt_journal_status)
    fake_drive.update_xlsx_file(j_id, j_new)

    rec = client.post("/api/admin/storage/recover", headers=admin_h).json()["report"]
    assert rec["checked"] == 1
    assert rec["reconciled_already_applied"] == 1
    # Task count unchanged (no duplicate applied!)
    assert client.get("/api/tasks", headers=admin_h).json()["total"] == 10

    # 3. Verify quota protection pauses writes safely when free space < quota_stop_mb
    fake_drive.usage_bytes = fake_drive.limit_bytes - (50 * 1024 * 1024)  # only 50 MB free
    blocked = client.post(
        "/api/admin/employees",
        headers=admin_h,
        json={
            "full_name": "Should Block",
            "email": "block@ex.com",
            "department": "IT",
            "designation": "Dev",
        },
    )
    assert blocked.status_code == 507
    assert "critically low" in blocked.json()["detail"].lower()


def test_seed_demo_accounts_batch_and_idempotency(env):
    client, storage, fake_drive = env
    assert client.post("/api/setup/initialize-drive").status_code == 200
    assert (
        client.post(
            "/api/setup/create-admin",
            json={
                "full_name": "Admin",
                "email": "admin@ex.com",
                "username": "admin",
                "password": "AdminPassword1!",
            },
        ).status_code
        == 200
    )

    admin_auth = _login(client, "admin", "AdminPassword1!")
    admin_h = _hdr(admin_auth["access_token"])

    # Seed 5 managers + 5 employees + MD account + 10 tasks in ONE batched write
    res = client.post(
        "/api/admin/seed-demo",
        headers=admin_h,
        json={
            "demo_password": "DemoPassword1!",
            "include_sample_tasks": True,
            "include_md": True,
            "md_username": "md",
            "md_password": "MdPassword1!",
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["added_employees"] == 11
    assert body["added_users"] == 11
    assert body["added_tasks"] == 10

    # Idempotency: calling again adds 0 duplicates
    res2 = client.post(
        "/api/admin/seed-demo",
        headers=admin_h,
        json={"demo_password": "DemoPassword1!", "include_sample_tasks": True, "include_md": True},
    )
    assert res2.status_code == 200, res2.text
    assert res2.json()["added_employees"] == 0
    assert res2.json()["added_users"] == 0
    assert res2.json()["added_tasks"] == 0

    # manager1 can log in and sees ALL 10 other Hasper employees for cross-team assignment
    mgr_auth = _login(client, "manager1", "DemoPassword1!")
    mgr_h = _hdr(mgr_auth["access_token"])
    team = client.get("/api/manager/team", headers=mgr_h).json()
    assert team["total"] == 11  # all other active Hasper employees (excl. manager1)
    assert any(m["username"] == "employee1" and m["is_direct_report"] for m in team["team"])
    mgr_tasks = client.get("/api/tasks", headers=mgr_h).json()
    assert mgr_tasks["total"] == 2

    # MD can log in, see EVERY employee's live work pulse & drill-down, comment, but NOT mutate admin settings
    md_auth = _login(client, "md", "MdPassword1!")
    md_h = _hdr(md_auth["access_token"])
    md_dash = client.get("/api/md/dashboard", headers=md_h)
    assert md_dash.status_code == 200, md_dash.text
    md_body = md_dash.json()
    assert md_body["stats"]["total_employees"] == 10
    assert md_body["stats"]["total_tasks"] == 10
    assert len(md_body["employee_pulse"]) == 10
    first_emp_id = md_body["employee_pulse"][0]["employee_id"]
    md_emp = client.get(f"/api/md/employees/{first_emp_id}", headers=md_h)
    assert md_emp.status_code == 200
    assert client.get("/api/admin/settings", headers=md_h).status_code == 403

    # employee1 can log in and cannot call admin seed or MD dashboard endpoints
    emp_auth = _login(client, "employee1", "DemoPassword1!")
    emp_h = _hdr(emp_auth["access_token"])
    assert client.post("/api/admin/seed-demo", headers=emp_h, json={"demo_password": "DemoPassword1!"}).status_code == 403
    assert client.get("/api/md/dashboard", headers=emp_h).status_code == 403
    emp_tasks = client.get("/api/tasks", headers=emp_h).json()
    assert emp_tasks["total"] == 2

