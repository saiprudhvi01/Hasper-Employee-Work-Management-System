"""Core Google Drive + Excel Storage Engine.

STRICT INVARIANT:
- Google Drive Excel (.xlsx) workbooks are the ONLY persistent storage for application data.
- NO SQLite, Postgres, MySQL, MongoDB, Redis, local JSON DB, or filesystem persistence.
- All Drive reads/writes happen in memory (BytesIO) via DriveClientProtocol.
- All writes are serialized through SingleWriterQueue and logged in Operation_Journal.xlsx.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Callable, Dict, List, Optional, Tuple

from backend.config import get_settings
from backend.drive.client import (
    DriveAPIError,
    DriveAuthError,
    DriveClientProtocol,
    DriveQuotaError,
    GoogleDriveClient,
)
from backend.queue.writer_queue import SingleWriterQueue
from backend.storage.cache import WorkbookReadCache
from backend.storage.excel_io import (
    create_workbook_bytes,
    mutate_workbook_bytes,
    read_workbook_sheets,
    replace_sheet_records,
    sheet_to_records,
)
from backend.storage.schemas import (
    ACTIVE_DATA_FOLDER_NAME,
    ACTIVITY_LOG_FILE,
    ACTIVITY_LOG_SHEETS,
    ARCHIVES_FOLDER_NAME,
    DATA_WORKBOOK_SHEETS,
    MASTER_INDEX_FILE,
    MASTER_INDEX_SHEETS,
    OPERATION_JOURNAL_FILE,
    OPERATION_JOURNAL_SHEETS,
    ROOT_FOLDER_NAME,
    STORAGE_CONFIG_FILE,
    STORAGE_CONFIG_SHEETS,
    SYSTEM_FOLDER_NAME,
)
from backend.utils.datetime_utils import is_overdue, today_iso, utc_now_iso
from backend.utils.ids import new_activity_id, new_operation_id, new_update_id
from backend.utils.validation import display_cell_text, sanitize_cell_text

logger = logging.getLogger(__name__)

DEFAULT_CONFIG_ITEMS = [
    ("organization_name", "Employee Work Management", "Organization name shown in the web portal."),
    ("warning_size_mb", "35.0", "Issue admin warning when active workbook exceeds this size (MB)."),
    ("rotate_size_mb", "40.0", "Automatically rotate active workbook when it exceeds this size (MB)."),
    ("rotate_max_tasks", "15000", "Automatically rotate active workbook when task count exceeds this number."),
    ("quota_warning_mb", "500.0", "Warn administrator when free Google Drive quota falls below this (MB)."),
    ("quota_stop_mb", "100.0", "Block new writes safely when free Google Drive quota falls below this (MB)."),
    ("cache_ttl_seconds", "45", "In-memory read cache TTL in seconds (invalidated immediately on writes)."),
    ("password_min_length", "8", "Minimum password length for user accounts."),
    ("allow_employee_on_hold", "true", "Allow employees to set task status to On Hold."),
]


def _default_config_rows() -> List[List[Any]]:
    settings = get_settings()
    now = utc_now_iso()
    overrides = {
        "warning_size_mb": str(settings.workbook_warning_size_mb),
        "rotate_size_mb": str(settings.workbook_rotate_size_mb),
        "rotate_max_tasks": str(settings.workbook_rotate_max_tasks),
        "quota_warning_mb": str(settings.drive_quota_warning_mb),
        "quota_stop_mb": str(settings.drive_quota_stop_mb),
        "cache_ttl_seconds": str(settings.cache_ttl_seconds),
    }
    rows: List[List[Any]] = []
    for k, default_v, desc in DEFAULT_CONFIG_ITEMS:
        rows.append([k, overrides.get(k, default_v), desc, now])
    return rows


class DriveExcelStorage:
    """Authoritative storage manager backed exclusively by Google Drive .xlsx workbooks."""

    def __init__(self, drive_client: Optional[DriveClientProtocol] = None) -> None:
        settings = get_settings()
        self.drive: DriveClientProtocol = drive_client or GoogleDriveClient()
        self.queue = SingleWriterQueue()
        self.cache = WorkbookReadCache(ttl_seconds=settings.cache_ttl_seconds)

        # In-memory discovery pointers (rebuilt from Google Drive on restart — never saved locally)
        self.folders: Dict[str, str] = {}
        self.system_files: Dict[str, str] = {}  # key -> Drive file ID
        self.active_workbook_id: str = ""
        self.active_workbook_drive_id: str = ""
        self.active_workbook_name: str = ""
        self.active_sequence: int = 1
        self.is_initialized: bool = False
        self.last_error: str = ""
        self.last_quota: Optional[Dict[str, Any]] = None
        self.last_recovery_report: Optional[Dict[str, Any]] = None
        self.last_successful_write_at: Optional[str] = None
        self.last_rotation_event: Optional[Dict[str, Any]] = None
        self._discover_lock = asyncio.Lock()

    @property
    def is_connected(self) -> bool:
        if isinstance(self.drive, GoogleDriveClient):
            return self.drive.has_refresh_token and get_settings().google_oauth_configured
        return True

    async def _run_drive(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        return await asyncio.to_thread(fn, *args, **kwargs)

    async def start(self) -> None:
        await self.queue.start()

    async def stop(self) -> None:
        await self.queue.stop()

    def reset_discovery_state(self) -> None:
        self.folders.clear()
        self.system_files.clear()
        self.active_workbook_id = ""
        self.active_workbook_drive_id = ""
        self.active_workbook_name = ""
        self.active_sequence = 1
        self.is_initialized = False
        self.cache.clear()

    # ------------------------------------------------------------------
    # Discovery & First-Time Initialization
    # ------------------------------------------------------------------
    async def try_discover_existing(self) -> bool:
        """Discover existing Employee_Work_Management folder & Master_Index.xlsx on startup."""
        if not self.is_connected:
            return False
        async with self._discover_lock:
            try:
                settings = get_settings()
                root_id = settings.drive_root_folder_id.strip()
                if root_id:
                    try:
                        meta = await self._run_drive(self.drive.get_file_metadata, root_id)
                        if meta.get("trashed"):
                            root_id = ""
                    except Exception:
                        root_id = ""

                if not root_id:
                    found = await self._run_drive(self.drive.find_folder, ROOT_FOLDER_NAME, None)
                    if not found:
                        self.is_initialized = False
                        return False
                    root_id = found["id"]

                system_folder = await self._run_drive(self.drive.find_folder, SYSTEM_FOLDER_NAME, root_id)
                if not system_folder:
                    self.is_initialized = False
                    return False

                master_meta = await self._run_drive(self.drive.find_file, MASTER_INDEX_FILE, system_folder["id"])
                if not master_meta:
                    self.is_initialized = False
                    return False

                self.folders["root"] = root_id
                self.folders["system"] = system_folder["id"]
                self.system_files["master_index"] = master_meta["id"]

                master_sheets = await self._read_workbook(master_meta["id"], use_cache=False)
                for frow in master_sheets.get("Folders", []):
                    key = str(frow.get("FolderKey", "")).strip()
                    fid = str(frow.get("DriveFolderID", "")).strip()
                    if key and fid:
                        self.folders[key] = fid

                # Ensure active_data and archives discovered even if missing from sheet
                if "active_data" not in self.folders:
                    ad = await self._run_drive(self.drive.find_folder, ACTIVE_DATA_FOLDER_NAME, root_id)
                    if ad:
                        self.folders["active_data"] = ad["id"]
                if "archives" not in self.folders:
                    ar = await self._run_drive(self.drive.find_folder, ARCHIVES_FOLDER_NAME, root_id)
                    if ar:
                        self.folders["archives"] = ar["id"]

                workbooks = master_sheets.get("Workbooks", [])
                for wb_row in workbooks:
                    wtype = str(wb_row.get("WorkbookType", "")).strip()
                    status = str(wb_row.get("Status", "")).strip().upper()
                    did = str(wb_row.get("DriveFileID", "")).strip()
                    if wtype == "storage_config" and did:
                        self.system_files["storage_config"] = did
                    elif wtype == "operation_journal" and did:
                        self.system_files["operation_journal"] = did
                    elif wtype == "activity_log" and did:
                        self.system_files["activity_log"] = did
                    elif wtype == "employee_data" and status == "ACTIVE" and did:
                        self.active_workbook_id = str(wb_row.get("WorkbookID", "")).strip()
                        self.active_workbook_drive_id = did
                        self.active_workbook_name = str(wb_row.get("FileName", "")).strip()
                        self.active_sequence = int(wb_row.get("Sequence") or 1)

                # Apply dynamic cache TTL from Storage_Config.xlsx
                if self.system_files.get("storage_config"):
                    cfg = await self.get_config()
                    try:
                        self.cache.set_ttl(int(float(cfg.get("cache_ttl_seconds", settings.cache_ttl_seconds))))
                    except ValueError:
                        pass

                self.is_initialized = bool(
                    self.active_workbook_drive_id
                    and self.system_files.get("master_index")
                    and self.system_files.get("storage_config")
                    and self.system_files.get("operation_journal")
                    and self.system_files.get("activity_log")
                )
                self.last_error = ""
                return self.is_initialized
            except (DriveAuthError, DriveQuotaError) as exc:
                self.last_error = str(exc)
                raise
            except Exception as exc:
                self.last_error = str(exc)
                logger.exception("Error discovering Drive folder structure")
                return False

    async def initialize_structure(self) -> Dict[str, Any]:
        """Idempotently create Employee_Work_Management/ folders and initial .xlsx workbooks."""
        if not self.is_connected:
            raise DriveAuthError("Connect Google Drive OAuth before initializing folders.")

        async def _do_init() -> Dict[str, Any]:
            # Check if already discovered
            existing = await self.try_discover_existing()
            if existing:
                return {
                    "already_initialized": True,
                    "root_folder_id": self.folders["root"],
                    "active_workbook": self.active_workbook_name,
                    "active_workbook_drive_id": self.active_workbook_drive_id,
                    "system_files": self.system_files,
                }

            await self.check_quota_for_write()
            now = utc_now_iso()

            root_folder = await self._ensure_folder(ROOT_FOLDER_NAME, None)
            sys_folder = await self._ensure_folder(SYSTEM_FOLDER_NAME, root_folder["id"])
            active_folder = await self._ensure_folder(ACTIVE_DATA_FOLDER_NAME, root_folder["id"])
            archives_folder = await self._ensure_folder(ARCHIVES_FOLDER_NAME, root_folder["id"])

            self.folders = {
                "root": root_folder["id"],
                "system": sys_folder["id"],
                "active_data": active_folder["id"],
                "archives": archives_folder["id"],
            }

            # Create system workbooks idempotently
            config_meta = await self._ensure_workbook(
                STORAGE_CONFIG_FILE,
                sys_folder["id"],
                STORAGE_CONFIG_SHEETS,
                {"Config": _default_config_rows()},
            )
            journal_meta = await self._ensure_workbook(
                OPERATION_JOURNAL_FILE,
                sys_folder["id"],
                OPERATION_JOURNAL_SHEETS,
            )
            activity_meta = await self._ensure_workbook(
                ACTIVITY_LOG_FILE,
                sys_folder["id"],
                ACTIVITY_LOG_SHEETS,
            )
            data_name = "Employee_Data_001.xlsx"
            data_meta = await self._ensure_workbook(
                data_name,
                active_folder["id"],
                DATA_WORKBOOK_SHEETS,
            )

            folder_rows = [
                ["root", ROOT_FOLDER_NAME, root_folder["id"], "", now],
                ["system", SYSTEM_FOLDER_NAME, sys_folder["id"], root_folder["id"], now],
                ["active_data", ACTIVE_DATA_FOLDER_NAME, active_folder["id"], root_folder["id"], now],
                ["archives", ARCHIVES_FOLDER_NAME, archives_folder["id"], root_folder["id"], now],
            ]
            wb_rows = [
                [
                    "SYS-CONFIG",
                    STORAGE_CONFIG_FILE,
                    config_meta["id"],
                    "storage_config",
                    sys_folder["id"],
                    SYSTEM_FOLDER_NAME,
                    "SYSTEM",
                    0,
                    0,
                    0,
                    0,
                    int(config_meta.get("size") or 0),
                    now,
                    now,
                    "",
                    "",
                    "",
                ],
                [
                    "SYS-JOURNAL",
                    OPERATION_JOURNAL_FILE,
                    journal_meta["id"],
                    "operation_journal",
                    sys_folder["id"],
                    SYSTEM_FOLDER_NAME,
                    "SYSTEM",
                    0,
                    0,
                    0,
                    0,
                    int(journal_meta.get("size") or 0),
                    now,
                    now,
                    "",
                    "",
                    "",
                ],
                [
                    "SYS-ACTIVITY",
                    ACTIVITY_LOG_FILE,
                    activity_meta["id"],
                    "activity_log",
                    sys_folder["id"],
                    SYSTEM_FOLDER_NAME,
                    "SYSTEM",
                    0,
                    0,
                    0,
                    0,
                    int(activity_meta.get("size") or 0),
                    now,
                    now,
                    "",
                    "",
                    "",
                ],
                [
                    "WB-001",
                    data_name,
                    data_meta["id"],
                    "employee_data",
                    active_folder["id"],
                    ACTIVE_DATA_FOLDER_NAME,
                    "ACTIVE",
                    1,
                    0,
                    0,
                    0,
                    int(data_meta.get("size") or 0),
                    now,
                    now,
                    "",
                    "",
                    "",
                ],
            ]
            meta_rows = [
                ["schema_version", "1.0", now],
                ["initialized_at", now, now],
                ["root_folder_id", root_folder["id"], now],
                ["active_workbook_id", "WB-001", now],
                ["next_sequence", "2", now],
            ]
            master_meta = await self._ensure_workbook(
                MASTER_INDEX_FILE,
                sys_folder["id"],
                MASTER_INDEX_SHEETS,
                {
                    "Folders": folder_rows,
                    "Workbooks": wb_rows,
                    "TaskLocationIndex": [],
                    "SystemMeta": meta_rows,
                },
            )

            self.system_files = {
                "master_index": master_meta["id"],
                "storage_config": config_meta["id"],
                "operation_journal": journal_meta["id"],
                "activity_log": activity_meta["id"],
            }
            self.active_workbook_id = "WB-001"
            self.active_workbook_drive_id = data_meta["id"]
            self.active_workbook_name = data_name
            self.active_sequence = 1
            self.is_initialized = True
            self.cache.clear()
            self.last_successful_write_at = now
            return {
                "already_initialized": False,
                "root_folder_id": root_folder["id"],
                "active_workbook": data_name,
                "active_workbook_drive_id": data_meta["id"],
                "system_files": dict(self.system_files),
            }

        return await self.queue.submit(
            operation_id=new_operation_id(),
            label="initialize_drive_structure",
            coro_factory=_do_init,
        )

    async def _ensure_folder(self, name: str, parent_id: Optional[str]) -> Dict[str, Any]:
        found = await self._run_drive(self.drive.find_folder, name, parent_id)
        if found:
            return found
        return await self._run_drive(self.drive.create_folder, name, parent_id)

    async def _ensure_workbook(
        self,
        name: str,
        parent_id: str,
        sheets_spec: Dict[str, List[str]],
        initial_rows: Optional[Dict[str, List[List[Any]]]] = None,
    ) -> Dict[str, Any]:
        found = await self._run_drive(self.drive.find_file, name, parent_id)
        if found:
            return found
        content = create_workbook_bytes(sheets_spec, initial_rows)
        return await self._run_drive(self.drive.create_xlsx_file, name, parent_id, content)

    # ------------------------------------------------------------------
    # Quota Checks
    # ------------------------------------------------------------------
    async def get_storage_quota(self, refresh: bool = True) -> Dict[str, Any]:
        if refresh or self.last_quota is None:
            quota = await self._run_drive(self.drive.get_storage_quota)
            self.last_quota = quota
        return dict(self.last_quota)

    async def check_quota_for_write(self) -> Optional[str]:
        """Return warning message if quota low; raise DriveQuotaError if critically low."""
        try:
            quota = await self.get_storage_quota(refresh=True)
        except DriveAuthError:
            raise
        except Exception as exc:
            logger.warning("Could not check Drive quota before write: %s", exc)
            return None

        free_mb = quota.get("free_mb")
        if free_mb is None:
            return None

        cfg_warn = get_settings().drive_quota_warning_mb
        cfg_stop = get_settings().drive_quota_stop_mb
        if self.is_initialized and self.system_files.get("storage_config"):
            try:
                cfg = await self.get_config()
                cfg_warn = float(cfg.get("quota_warning_mb", cfg_warn))
                cfg_stop = float(cfg.get("quota_stop_mb", cfg_stop))
            except Exception:
                pass

        if free_mb <= cfg_stop:
            raise DriveQuotaError(
                f"Google Drive storage critically low ({free_mb:.1f} MB remaining; stop threshold {cfg_stop:.1f} MB). "
                "Writes are paused to preserve existing data. Free up space in Google Drive (empty Trash, remove large files)."
            )
        if free_mb <= cfg_warn:
            return (
                f"Low Google Drive storage warning: {free_mb:.1f} MB free "
                f"(warning threshold {cfg_warn:.1f} MB). Remember that all folders share your personal Google quota."
            )
        return None

    # ------------------------------------------------------------------
    # Low-Level Cached Read & Verified Upload Helpers
    # ------------------------------------------------------------------
    async def _read_workbook(self, file_id: str, use_cache: bool = True) -> Dict[str, List[Dict[str, Any]]]:
        if use_cache:
            cached = self.cache.get(file_id)
            if cached is not None:
                return cached.sheets
        raw = await self._run_drive(self.drive.download_file, file_id)
        parsed = read_workbook_sheets(raw)
        self.cache.set(file_id, parsed, raw_size_bytes=len(raw))
        return parsed

    async def _read_workbook_raw_and_parsed(
        self, file_id: str
    ) -> Tuple[bytes, Dict[str, List[Dict[str, Any]]]]:
        raw = await self._run_drive(self.drive.download_file, file_id)
        parsed = read_workbook_sheets(raw)
        return raw, parsed

    async def _upload_and_verify(
        self, file_id: str, new_bytes: bytes, expected_sheets: Optional[List[str]] = None
    ) -> Dict[str, Any]:
        meta = await self._run_drive(self.drive.update_xlsx_file, file_id, new_bytes)
        uploaded_size = int(meta.get("size") or 0)
        # Verify Drive recorded a plausible non-zero file size
        if uploaded_size > 0 and abs(uploaded_size - len(new_bytes)) > 4096:
            logger.warning(
                "Uploaded file %s size mismatch: local=%d drive=%d", file_id, len(new_bytes), uploaded_size
            )
        self.cache.invalidate(file_id)
        self.last_successful_write_at = utc_now_iso()
        return meta

    # ------------------------------------------------------------------
    # Configuration & Index Reads
    # ------------------------------------------------------------------
    async def get_config(self, use_cache: bool = True) -> Dict[str, str]:
        fid = self.system_files.get("storage_config", "")
        if not fid:
            return {}
        sheets = await self._read_workbook(fid, use_cache=use_cache)
        out: Dict[str, str] = {}
        for row in sheets.get("Config", []):
            k = str(row.get("Key", "")).strip()
            if k:
                out[k] = str(row.get("Value", "")).strip()
        return out

    async def get_config_records(self) -> List[Dict[str, Any]]:
        fid = self.system_files.get("storage_config", "")
        if not fid:
            return []
        sheets = await self._read_workbook(fid, use_cache=True)
        return sheets.get("Config", [])

    async def read_master_index(self, use_cache: bool = True) -> Dict[str, List[Dict[str, Any]]]:
        fid = self.system_files.get("master_index", "")
        if not fid:
            return {}
        return await self._read_workbook(fid, use_cache=use_cache)

    async def read_journal_entries(self, use_cache: bool = False) -> List[Dict[str, Any]]:
        fid = self.system_files.get("operation_journal", "")
        if not fid:
            return []
        sheets = await self._read_workbook(fid, use_cache=use_cache)
        return sheets.get("Journal", [])

    async def read_activity_logs(self, limit: int = 500) -> List[Dict[str, Any]]:
        fid = self.system_files.get("activity_log", "")
        if not fid:
            return []
        sheets = await self._read_workbook(fid, use_cache=True)
        rows = list(sheets.get("ActivityLog", []))
        rows.reverse()
        return [
            {
                "activity_id": str(r.get("Activity ID", "")),
                "user_id": str(r.get("User ID", "")),
                "action": str(r.get("Action", "")),
                "description": display_cell_text(str(r.get("Description", ""))),
                "timestamp": str(r.get("Timestamp", "")),
            }
            for r in rows[:limit]
        ]

    # ------------------------------------------------------------------
    # Active Workbook Reads (Clean Normalized Dicts)
    # ------------------------------------------------------------------
    async def read_active_data(self, use_cache: bool = True) -> Dict[str, List[Dict[str, Any]]]:
        if not self.active_workbook_drive_id:
            raise DriveAPIError("Active Excel workbook is not initialized.")
        return await self._read_workbook(self.active_workbook_drive_id, use_cache=use_cache)

    async def get_employees(self, use_cache: bool = True) -> List[Dict[str, Any]]:
        sheets = await self.read_active_data(use_cache=use_cache)
        return sheets.get("Employees", [])

    async def get_users(self, use_cache: bool = True) -> List[Dict[str, Any]]:
        sheets = await self.read_active_data(use_cache=use_cache)
        return sheets.get("Users", [])

    async def get_user_by_id(self, user_id: str) -> Optional[Dict[str, Any]]:
        for u in await self.get_users(use_cache=True):
            if str(u.get("User ID", "")).strip() == user_id:
                return u
        return None

    async def get_user_by_username(self, username: str) -> Optional[Dict[str, Any]]:
        target = (username or "").strip().lower()
        for u in await self.get_users(use_cache=False):
            if str(u.get("Username", "")).strip().lower() == target:
                return u
        return None

    async def get_employee_by_id(self, employee_id: str) -> Optional[Dict[str, Any]]:
        for e in await self.get_employees(use_cache=True):
            if str(e.get("Employee ID", "")).strip() == employee_id:
                return e
        return None

    async def get_tasks(self, use_cache: bool = True) -> List[Dict[str, Any]]:
        sheets = await self.read_active_data(use_cache=use_cache)
        return sheets.get("Tasks", [])

    async def get_task_updates(self, task_id: Optional[str] = None, use_cache: bool = True) -> List[Dict[str, Any]]:
        sheets = await self.read_active_data(use_cache=use_cache)
        rows = sheets.get("TaskUpdates", [])
        if task_id:
            rows = [r for r in rows if str(r.get("Task ID", "")).strip() == task_id]
        return rows

    async def count_users(self) -> int:
        if not self.is_initialized:
            return 0
        users = await self.get_users(use_cache=False)
        return len(users)

    # ------------------------------------------------------------------
    # Historical / Archived Search (Uses Master_Index.xlsx!)
    # ------------------------------------------------------------------
    async def search_tasks_across_workbooks(
        self,
        *,
        include_archived: bool = False,
        task_id: Optional[str] = None,
        status: Optional[str] = None,
        employee_id: Optional[str] = None,
        manager_id: Optional[str] = None,
        date_from: Optional[str] = None,
        date_to: Optional[str] = None,
        query: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Retrieve tasks from active workbook and (optionally) ONLY relevant archived workbooks."""
        master = await self.read_master_index(use_cache=True)
        workbooks = master.get("Workbooks", [])
        task_index = master.get("TaskLocationIndex", [])

        candidate_drive_ids: List[Tuple[str, str, str]] = []  # (wb_id, drive_id, status_label)

        if include_archived and task_id:
            # Fast targeted lookup using TaskLocationIndex!
            for idx_row in task_index:
                if str(idx_row.get("TaskID", "")).strip().upper() == task_id.strip().upper():
                    did = str(idx_row.get("DriveFileID", "")).strip()
                    wid = str(idx_row.get("WorkbookID", "")).strip()
                    if did:
                        wb_status = "ARCHIVED" if did != self.active_workbook_drive_id else "ACTIVE"
                        candidate_drive_ids.append((wid, did, wb_status))
                    break

        if not candidate_drive_ids:
            # Always include active workbook unless searching archived-only externally
            if self.active_workbook_drive_id:
                candidate_drive_ids.append(
                    (self.active_workbook_id, self.active_workbook_drive_id, "ACTIVE")
                )
            if include_archived:
                for wb in workbooks:
                    if str(wb.get("WorkbookType", "")) != "employee_data":
                        continue
                    if str(wb.get("Status", "")).upper() != "ARCHIVED":
                        continue
                    did = str(wb.get("DriveFileID", "")).strip()
                    wid = str(wb.get("WorkbookID", "")).strip()
                    min_d = str(wb.get("MinTaskDate", "")).strip()[:10]
                    max_d = str(wb.get("MaxTaskDate", "")).strip()[:10]
                    # Narrow by date range using Master_Index metadata!
                    if date_from and max_d and max_d < date_from:
                        continue
                    if date_to and min_d and min_d > date_to:
                        continue
                    # Further narrow via TaskLocationIndex when filtering by employee/manager/status
                    if (employee_id or manager_id or status) and task_index:
                        has_match = any(
                            str(ix.get("DriveFileID", "")) == did
                            and (not employee_id or str(ix.get("AssignedEmployeeID", "")) == employee_id)
                            and (not manager_id or str(ix.get("AssignedManagerID", "")) == manager_id)
                            and (not status or str(ix.get("Status", "")).lower() == status.lower())
                            for ix in task_index
                        )
                        if not has_match:
                            continue
                    if did and all(x[1] != did for x in candidate_drive_ids):
                        candidate_drive_ids.append((wid, did, "ARCHIVED"))

        results: List[Dict[str, Any]] = []
        q_low = (query or "").strip().lower()
        for wb_id, drive_id, wb_state in candidate_drive_ids:
            sheets = await self._read_workbook(drive_id, use_cache=True)
            for row in sheets.get("Tasks", []):
                tid = str(row.get("Task ID", "")).strip()
                if task_id and tid.upper() != task_id.strip().upper():
                    continue
                if employee_id and str(row.get("Assigned Employee ID", "")).strip() != employee_id:
                    continue
                if manager_id and str(row.get("Assigned Manager ID", "")).strip() != manager_id:
                    continue
                r_status = str(row.get("Status", "")).strip()
                if status and r_status.lower() != status.lower():
                    continue
                created_d = str(row.get("Created Date", "")).strip()[:10]
                due_d = str(row.get("Due Date", "")).strip()[:10]
                if date_from and (created_d < date_from and due_d < date_from):
                    continue
                if date_to and (created_d > date_to and due_d > date_to):
                    continue
                if q_low:
                    haystack = f"{tid} {row.get('Task Title', '')} {row.get('Description', '')}".lower()
                    if q_low not in haystack:
                        continue
                item = dict(row)
                item["_workbook_id"] = wb_id
                item["_workbook_status"] = wb_state
                item["_drive_file_id"] = drive_id
                results.append(item)
        return results

    async def get_task_with_history(self, task_id: str) -> Optional[Tuple[Dict[str, Any], List[Dict[str, Any]]]]:
        """Find a task across active or archived workbooks using Master_Index.xlsx."""
        # Fast path: active workbook
        active_sheets = await self.read_active_data(use_cache=True)
        for row in active_sheets.get("Tasks", []):
            if str(row.get("Task ID", "")).strip() == task_id:
                updates = [
                    u for u in active_sheets.get("TaskUpdates", []) if str(u.get("Task ID", "")).strip() == task_id
                ]
                item = dict(row)
                item["_workbook_id"] = self.active_workbook_id
                item["_workbook_status"] = "ACTIVE"
                item["_drive_file_id"] = self.active_workbook_drive_id
                return item, updates

        # Fallback: indexed lookup in archived workbooks
        master = await self.read_master_index(use_cache=True)
        for ix in master.get("TaskLocationIndex", []):
            if str(ix.get("TaskID", "")).strip() == task_id:
                did = str(ix.get("DriveFileID", "")).strip()
                wid = str(ix.get("WorkbookID", "")).strip()
                if not did or did == self.active_workbook_drive_id:
                    continue
                sheets = await self._read_workbook(did, use_cache=True)
                for row in sheets.get("Tasks", []):
                    if str(row.get("Task ID", "")).strip() == task_id:
                        updates = [
                            u for u in sheets.get("TaskUpdates", []) if str(u.get("Task ID", "")).strip() == task_id
                        ]
                        item = dict(row)
                        item["_workbook_id"] = wid
                        item["_workbook_status"] = "ARCHIVED"
                        item["_drive_file_id"] = did
                        return item, updates
        return None

    # ------------------------------------------------------------------
    # Journal Helpers (Used by Write Pipeline & RecoveryManager)
    # ------------------------------------------------------------------
    async def operation_exists_in_workbook(self, drive_file_id: str, operation_id: str) -> bool:
        sheets = await self._read_workbook(drive_file_id, use_cache=False)
        for row in sheets.get("OperationLog", []):
            if str(row.get("Operation ID", "")).strip() == operation_id:
                return True
        return False

    async def _append_journal_entry(
        self,
        *,
        operation_id: str,
        idempotency_key: str,
        op_type: str,
        target_wb_id: str,
        target_drive_id: str,
        target_record: str,
        actor_user_id: str,
        status: str,
        payload_json: str,
    ) -> None:
        fid = self.system_files["operation_journal"]
        raw = await self._run_drive(self.drive.download_file, fid)
        now = utc_now_iso()

        def _mutate(wb: Any) -> None:
            ws = wb["Journal"]
            headers, records = sheet_to_records(ws)
            # Prevent duplicate journal entries for same OperationID
            if any(str(r.get("OperationID", "")) == operation_id for r in records):
                return
            records.append(
                {
                    "OperationID": operation_id,
                    "IdempotencyKey": idempotency_key,
                    "OperationType": op_type,
                    "TargetWorkbookID": target_wb_id,
                    "TargetDriveFileID": target_drive_id,
                    "TargetRecord": target_record,
                    "ActorUserID": actor_user_id,
                    "Status": status,
                    "PayloadJSON": payload_json,
                    "AttemptCount": 1,
                    "ErrorMessage": "",
                    "CreatedDate": now,
                    "UpdatedDate": now,
                    "CompletedDate": now if status == "COMPLETED" else "",
                }
            )
            replace_sheet_records(ws, OPERATION_JOURNAL_SHEETS["Journal"], records)

        new_bytes, _ = mutate_workbook_bytes(raw, OPERATION_JOURNAL_SHEETS, _mutate)
        await self._upload_and_verify(fid, new_bytes, ["Journal"])

    async def mark_journal_status(
        self,
        operation_id: str,
        *,
        status: str,
        error_message: str = "",
        increment_attempt: bool = False,
    ) -> None:
        fid = self.system_files["operation_journal"]
        raw = await self._run_drive(self.drive.download_file, fid)
        now = utc_now_iso()

        def _mutate(wb: Any) -> None:
            ws = wb["Journal"]
            _, records = sheet_to_records(ws)
            for rec in records:
                if str(rec.get("OperationID", "")).strip() == operation_id:
                    rec["Status"] = status
                    rec["UpdatedDate"] = now
                    if error_message:
                        rec["ErrorMessage"] = sanitize_cell_text(error_message, 500)
                    if increment_attempt:
                        rec["AttemptCount"] = int(rec.get("AttemptCount") or 0) + 1
                    if status == "COMPLETED":
                        rec["CompletedDate"] = now
                    break
            replace_sheet_records(ws, OPERATION_JOURNAL_SHEETS["Journal"], records)

        new_bytes, _ = mutate_workbook_bytes(raw, OPERATION_JOURNAL_SHEETS, _mutate)
        await self._upload_and_verify(fid, new_bytes, ["Journal"])

    async def append_activity_log(self, user_id: str, action: str, description: str) -> None:
        fid = self.system_files.get("activity_log", "")
        if not fid:
            return
        try:
            raw = await self._run_drive(self.drive.download_file, fid)
            now = utc_now_iso()

            def _mutate(wb: Any) -> None:
                ws = wb["ActivityLog"]
                ws.append(
                    [
                        new_activity_id(),
                        user_id,
                        sanitize_cell_text(action, 100),
                        sanitize_cell_text(description, 600),
                        now,
                    ]
                )

            new_bytes, _ = mutate_workbook_bytes(raw, ACTIVITY_LOG_SHEETS, _mutate)
            await self._upload_and_verify(fid, new_bytes, ["ActivityLog"])
        except Exception as exc:
            logger.warning("Failed to append Activity_Log.xlsx entry: %s", exc)

    # ------------------------------------------------------------------
    # Single-Writer Journaled Execution Pipeline
    # ------------------------------------------------------------------
    async def execute_write(
        self,
        *,
        op_type: str,
        payload: Dict[str, Any],
        target_record: str,
        actor_user_id: str,
        activity_action: Optional[str] = None,
        activity_description: Optional[str] = None,
        idempotency_key: str = "",
        operation_id: Optional[str] = None,
        skip_journal: bool = False,
    ) -> Dict[str, Any]:
        """Queue and execute a write with durable Operation_Journal.xlsx tracking."""
        if not self.is_initialized:
            raise DriveAPIError("Google Drive storage is not initialized yet.")

        op_id = operation_id or new_operation_id()

        async def _run() -> Dict[str, Any]:
            quota_warning = await self.check_quota_for_write()

            if op_type == "update_config":
                target_wb_id = "SYS-CONFIG"
                target_drive_id = self.system_files["storage_config"]
            elif op_type == "rotate_workbook":
                target_wb_id = self.active_workbook_id
                target_drive_id = self.active_workbook_drive_id
            else:
                target_wb_id = self.active_workbook_id
                target_drive_id = self.active_workbook_drive_id

            # Sanitize payload JSON for journal (note: password hashes are hashed Argon2id, never plaintext)
            payload_json = json.dumps(payload, default=str)

            # STEP 1: Persist PENDING journal entry to Google Drive BEFORE mutating data workbook
            if not skip_journal:
                await self._append_journal_entry(
                    operation_id=op_id,
                    idempotency_key=idempotency_key,
                    op_type=op_type,
                    target_wb_id=target_wb_id,
                    target_drive_id=target_drive_id,
                    target_record=target_record,
                    actor_user_id=actor_user_id,
                    status="PENDING",
                    payload_json=payload_json,
                )

            try:
                # STEP 2: Apply mutation to target workbook (idempotent via OperationLog)
                if op_type == "update_config":
                    result = await self._apply_config_update(payload)
                elif op_type == "rotate_workbook":
                    result = await self._perform_rotation(reason=payload.get("reason", "Manual rotation"))
                else:
                    result = await self._apply_data_workbook_mutation(
                        operation_id=op_id,
                        op_type=op_type,
                        payload=payload,
                        target_record=target_record,
                        drive_file_id=target_drive_id,
                        wb_id=target_wb_id,
                    )

                # STEP 3: Update Master_Index.xlsx for task index / workbook stats
                if op_type not in ("update_config", "rotate_workbook", "record_login"):
                    await self._sync_master_index_after_write(
                        wb_id=target_wb_id,
                        drive_file_id=target_drive_id,
                        op_type=op_type,
                        result=result,
                    )

                # STEP 4: Mark journal COMPLETED
                if not skip_journal:
                    await self.mark_journal_status(op_id, status="COMPLETED")

                # STEP 5: Append audit ActivityLog (best effort after durable commit)
                if activity_action and activity_description:
                    await self.append_activity_log(actor_user_id, activity_action, activity_description)

                # STEP 6: Auto-rotation check after task/update writes
                rotation_info = None
                if op_type in ("create_task", "update_task_progress", "update_task_admin", "add_manager_comment"):
                    rotation_info = await self._maybe_auto_rotate(result.get("_workbook_size_bytes", 0), result.get("_task_count", 0))

                out = {
                    "operation_id": op_id,
                    "result": {k: v for k, v in result.items() if not str(k).startswith("_")},
                }
                if quota_warning:
                    out["warning"] = quota_warning
                if rotation_info:
                    out["rotation"] = rotation_info
                return out
            except Exception as exc:
                if not skip_journal:
                    try:
                        await self.mark_journal_status(
                            op_id,
                            status="FAILED_RETRYABLE" if isinstance(exc, DriveAPIError) else "FAILED",
                            error_message=str(exc),
                        )
                    except Exception as jexc:
                        logger.error("Could not update journal after failure for %s: %s", op_id, jexc)
                raise

        return await self.queue.submit(
            operation_id=op_id,
            label=op_type,
            idempotency_key=idempotency_key,
            coro_factory=_run,
        )

    async def replay_operation(
        self,
        *,
        operation_id: str,
        op_type: str,
        payload: Dict[str, Any],
        target_workbook_id: str,
        target_drive_file_id: str,
    ) -> Dict[str, Any]:
        """Replay an incomplete journal operation safely using its original OperationID."""
        if op_type == "update_config":
            await self._apply_config_update(payload)
        else:
            drive_id = target_drive_file_id or self.active_workbook_drive_id
            wb_id = target_workbook_id or self.active_workbook_id
            res = await self._apply_data_workbook_mutation(
                operation_id=operation_id,
                op_type=op_type,
                payload=payload,
                target_record=str(payload.get("task_id") or payload.get("employee_id") or payload.get("user_id") or ""),
                drive_file_id=drive_id,
                wb_id=wb_id,
            )
            await self._sync_master_index_after_write(wb_id=wb_id, drive_file_id=drive_id, op_type=op_type, result=res)
        await self.mark_journal_status(
            operation_id,
            status="COMPLETED",
            error_message="Recovered and replayed safely on startup.",
            increment_attempt=True,
        )
        return {"operation_id": operation_id, "status": "COMPLETED"}

    # ------------------------------------------------------------------
    # Target Workbook Mutations (Idempotent via OperationLog)
    # ------------------------------------------------------------------
    async def _apply_config_update(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        fid = self.system_files["storage_config"]
        updates: Dict[str, Any] = payload.get("updates", {})
        raw = await self._run_drive(self.drive.download_file, fid)
        now = utc_now_iso()

        def _mutate(wb: Any) -> Dict[str, Any]:
            ws = wb["Config"]
            _, records = sheet_to_records(ws)
            by_key = {str(r.get("Key", "")).strip(): r for r in records}
            for k, v in updates.items():
                if k in by_key:
                    by_key[k]["Value"] = str(v)
                    by_key[k]["UpdatedDate"] = now
                else:
                    records.append({"Key": k, "Value": str(v), "Description": "Custom setting", "UpdatedDate": now})
            replace_sheet_records(ws, STORAGE_CONFIG_SHEETS["Config"], records)
            return {"updated_keys": list(updates.keys())}

        new_bytes, res = mutate_workbook_bytes(raw, STORAGE_CONFIG_SHEETS, _mutate)
        await self._upload_and_verify(fid, new_bytes, ["Config"])

        if "cache_ttl_seconds" in updates:
            try:
                self.cache.set_ttl(int(float(updates["cache_ttl_seconds"])))
            except ValueError:
                pass
        return res

    async def _apply_data_workbook_mutation(
        self,
        *,
        operation_id: str,
        op_type: str,
        payload: Dict[str, Any],
        target_record: str,
        drive_file_id: str,
        wb_id: str,
    ) -> Dict[str, Any]:
        raw = await self._run_drive(self.drive.download_file, drive_file_id)
        now = utc_now_iso()

        def _mutate(wb: Any) -> Dict[str, Any]:
            # Workbook-level idempotency check
            op_ws = wb["OperationLog"]
            _, op_records = sheet_to_records(op_ws)
            if op_type != "record_login" and any(
                str(r.get("Operation ID", "")).strip() == operation_id for r in op_records
            ):
                _, tasks_now = sheet_to_records(wb["Tasks"])
                return {"duplicate_skipped": True, "_task_count": len(tasks_now)}

            result: Dict[str, Any] = {}
            if op_type == "add_employee":
                ws = wb["Employees"]
                _, recs = sheet_to_records(ws)
                eid = payload["Employee ID"]
                if any(str(r.get("Email", "")).lower() == str(payload["Email"]).lower() for r in recs):
                    raise ValueError(f"An employee with email '{payload['Email']}' already exists.")
                if any(str(r.get("Employee ID", "")) == eid for r in recs):
                    raise ValueError(f"Employee ID '{eid}' already exists.")
                recs.append(dict(payload))
                replace_sheet_records(ws, DATA_WORKBOOK_SHEETS["Employees"], recs)
                result = {"employee": dict(payload), "_employee_count": len(recs)}

            elif op_type == "update_employee":
                ws = wb["Employees"]
                _, recs = sheet_to_records(ws)
                eid = payload["employee_id"]
                fields = payload["fields"]
                target = next((r for r in recs if str(r.get("Employee ID", "")) == eid), None)
                if not target:
                    raise ValueError(f"Employee '{eid}' not found.")
                if "Email" in fields:
                    new_em = str(fields["Email"]).lower()
                    if any(
                        str(r.get("Employee ID", "")) != eid and str(r.get("Email", "")).lower() == new_em
                        for r in recs
                    ):
                        raise ValueError(f"Email '{new_em}' is already used by another employee.")
                for k, v in fields.items():
                    if k in DATA_WORKBOOK_SHEETS["Employees"] and k not in ("Employee ID", "Created Date"):
                        target[k] = v
                replace_sheet_records(ws, DATA_WORKBOOK_SHEETS["Employees"], recs)
                result = {"employee": dict(target), "_employee_count": len(recs)}

            elif op_type == "deactivate_employee":
                emp_ws = wb["Employees"]
                usr_ws = wb["Users"]
                _, emp_recs = sheet_to_records(emp_ws)
                _, usr_recs = sheet_to_records(usr_ws)
                eid = payload["employee_id"]
                target = next((r for r in emp_recs if str(r.get("Employee ID", "")) == eid), None)
                if not target:
                    raise ValueError(f"Employee '{eid}' not found.")
                new_status = payload.get("status", "Inactive")
                target["Account Status"] = new_status
                for u in usr_recs:
                    if str(u.get("Employee ID", "")) == eid:
                        u["Account Status"] = new_status
                        if new_status != "Active":
                            u["Token Version"] = int(u.get("Token Version") or 1) + 1
                replace_sheet_records(emp_ws, DATA_WORKBOOK_SHEETS["Employees"], emp_recs)
                replace_sheet_records(usr_ws, DATA_WORKBOOK_SHEETS["Users"], usr_recs)
                result = {"employee_id": eid, "status": new_status, "_employee_count": len(emp_recs)}

            elif op_type == "create_user":
                emp_ws = wb["Employees"]
                usr_ws = wb["Users"]
                _, emp_recs = sheet_to_records(emp_ws)
                _, usr_recs = sheet_to_records(usr_ws)
                # Optional paired employee record (used during first admin setup)
                if payload.get("employee"):
                    emp_row = dict(payload["employee"])
                    if not any(str(r.get("Employee ID", "")) == emp_row["Employee ID"] for r in emp_recs):
                        emp_recs.append(emp_row)
                        replace_sheet_records(emp_ws, DATA_WORKBOOK_SHEETS["Employees"], emp_recs)
                usr_row = dict(payload["user"])
                uname = str(usr_row["Username"]).lower()
                if any(str(r.get("Username", "")).lower() == uname for r in usr_recs):
                    raise ValueError(f"Username '{uname}' is already taken.")
                if usr_row.get("Employee ID") and any(
                    str(r.get("Employee ID", "")) == usr_row["Employee ID"] for r in usr_recs
                ):
                    raise ValueError(f"Employee '{usr_row['Employee ID']}' already has a login account.")
                usr_recs.append(usr_row)
                replace_sheet_records(usr_ws, DATA_WORKBOOK_SHEETS["Users"], usr_recs)
                result = {
                    "user": {k: v for k, v in usr_row.items() if k != "Password Hash"},
                    "_employee_count": len(emp_recs),
                }

            elif op_type == "update_user":
                usr_ws = wb["Users"]
                _, usr_recs = sheet_to_records(usr_ws)
                uid = payload["user_id"]
                fields = payload["fields"]
                target = next((r for r in usr_recs if str(r.get("User ID", "")) == uid), None)
                if not target:
                    raise ValueError(f"User account '{uid}' not found.")
                if "Role" in fields and str(fields["Role"]).lower() != str(target.get("Role", "")).lower():
                    target["Role"] = str(fields["Role"]).lower()
                    target["Token Version"] = int(target.get("Token Version") or 1) + 1
                if "Account Status" in fields:
                    target["Account Status"] = fields["Account Status"]
                    if fields["Account Status"] != "Active":
                        target["Token Version"] = int(target.get("Token Version") or 1) + 1
                replace_sheet_records(usr_ws, DATA_WORKBOOK_SHEETS["Users"], usr_recs)
                result = {"user": {k: v for k, v in target.items() if k != "Password Hash"}}

            elif op_type == "reset_password":
                usr_ws = wb["Users"]
                _, usr_recs = sheet_to_records(usr_ws)
                uid = payload["user_id"]
                target = next((r for r in usr_recs if str(r.get("User ID", "")) == uid), None)
                if not target:
                    raise ValueError(f"User account '{uid}' not found.")
                target["Password Hash"] = payload["password_hash"]
                target["Token Version"] = int(target.get("Token Version") or 1) + 1
                replace_sheet_records(usr_ws, DATA_WORKBOOK_SHEETS["Users"], usr_recs)
                result = {"user_id": uid, "password_reset": True}

            elif op_type == "record_login":
                usr_ws = wb["Users"]
                _, usr_recs = sheet_to_records(usr_ws)
                uid = payload["user_id"]
                for u in usr_recs:
                    if str(u.get("User ID", "")) == uid:
                        u["Last Login"] = payload.get("last_login", now)
                        break
                replace_sheet_records(usr_ws, DATA_WORKBOOK_SHEETS["Users"], usr_recs)
                result = {"user_id": uid}

            elif op_type == "revoke_sessions":
                usr_ws = wb["Users"]
                _, usr_recs = sheet_to_records(usr_ws)
                uid = payload["user_id"]
                for u in usr_recs:
                    if str(u.get("User ID", "")) == uid:
                        u["Token Version"] = int(u.get("Token Version") or 1) + 1
                        break
                replace_sheet_records(usr_ws, DATA_WORKBOOK_SHEETS["Users"], usr_recs)
                result = {"user_id": uid, "revoked": True}

            elif op_type == "create_task":
                t_ws = wb["Tasks"]
                u_ws = wb["TaskUpdates"]
                _, t_recs = sheet_to_records(t_ws)
                _, u_recs = sheet_to_records(u_ws)
                task = dict(payload["task"])
                if any(str(r.get("Task ID", "")) == task["Task ID"] for r in t_recs):
                    raise ValueError(f"Task '{task['Task ID']}' already exists.")
                t_recs.append(task)
                u_recs.append(
                    {
                        "Update ID": payload.get("initial_update_id") or new_update_id(),
                        "Task ID": task["Task ID"],
                        "Employee ID": payload.get("actor_employee_id", task["Assigned Manager ID"]),
                        "Previous Status": "",
                        "New Status": task["Status"],
                        "Completion Percentage": task["Completion Percentage"],
                        "Comment": sanitize_cell_text(f"Task created and assigned to {task['Assigned Employee ID']}."),
                        "Updated Date": now,
                        "Author Role": payload.get("actor_role", "manager"),
                    }
                )
                replace_sheet_records(t_ws, DATA_WORKBOOK_SHEETS["Tasks"], t_recs)
                replace_sheet_records(u_ws, DATA_WORKBOOK_SHEETS["TaskUpdates"], u_recs)
                result = {"task": task, "_task_index_row": task, "_task_count": len(t_recs), "_update_count": len(u_recs)}

            elif op_type == "update_task_progress":
                t_ws = wb["Tasks"]
                u_ws = wb["TaskUpdates"]
                _, t_recs = sheet_to_records(t_ws)
                _, u_recs = sheet_to_records(u_ws)
                tid = payload["task_id"]
                target = next((r for r in t_recs if str(r.get("Task ID", "")) == tid), None)
                if not target:
                    raise ValueError(f"Task '{tid}' not found in active workbook.")
                prev_status = str(target.get("Status", ""))
                new_status = payload["new_status"]
                new_pct = payload["completion_percentage"]
                comment = payload.get("comment", "")
                if new_status == "Completed":
                    new_pct = 100
                elif new_pct == 100 and new_status != "Completed":
                    new_status = "Completed"
                target["Status"] = new_status
                target["Completion Percentage"] = int(new_pct)
                target["Updated Date"] = now
                if comment:
                    target["Employee Comments"] = comment
                upd_row = {
                    "Update ID": payload.get("update_id") or new_update_id(),
                    "Task ID": tid,
                    "Employee ID": payload["actor_employee_id"],
                    "Previous Status": prev_status,
                    "New Status": new_status,
                    "Completion Percentage": int(new_pct),
                    "Comment": comment,
                    "Updated Date": now,
                    "Author Role": payload.get("actor_role", "employee"),
                }
                u_recs.append(upd_row)
                replace_sheet_records(t_ws, DATA_WORKBOOK_SHEETS["Tasks"], t_recs)
                replace_sheet_records(u_ws, DATA_WORKBOOK_SHEETS["TaskUpdates"], u_recs)
                result = {
                    "task": dict(target),
                    "update": upd_row,
                    "_task_index_row": dict(target),
                    "_task_count": len(t_recs),
                    "_update_count": len(u_recs),
                }

            elif op_type in ("update_task_admin", "add_manager_comment"):
                t_ws = wb["Tasks"]
                u_ws = wb["TaskUpdates"]
                _, t_recs = sheet_to_records(t_ws)
                _, u_recs = sheet_to_records(u_ws)
                tid = payload["task_id"]
                target = next((r for r in t_recs if str(r.get("Task ID", "")) == tid), None)
                if not target:
                    raise ValueError(f"Task '{tid}' not found in active workbook.")
                prev_status = str(target.get("Status", ""))
                fields = payload.get("fields", {})
                comment = payload.get("comment", "")
                for k, v in fields.items():
                    if k in DATA_WORKBOOK_SHEETS["Tasks"] and k not in ("Task ID", "Created Date"):
                        target[k] = v
                if str(target.get("Status", "")) == "Completed":
                    target["Completion Percentage"] = 100
                if comment:
                    target["Manager Comments"] = comment
                target["Updated Date"] = now
                upd_row = {
                    "Update ID": payload.get("update_id") or new_update_id(),
                    "Task ID": tid,
                    "Employee ID": payload["actor_employee_id"],
                    "Previous Status": prev_status,
                    "New Status": target.get("Status", ""),
                    "Completion Percentage": int(target.get("Completion Percentage") or 0),
                    "Comment": comment or "Task details updated.",
                    "Updated Date": now,
                    "Author Role": payload.get("actor_role", "manager"),
                }
                u_recs.append(upd_row)
                replace_sheet_records(t_ws, DATA_WORKBOOK_SHEETS["Tasks"], t_recs)
                replace_sheet_records(u_ws, DATA_WORKBOOK_SHEETS["TaskUpdates"], u_recs)
                result = {
                    "task": dict(target),
                    "update": upd_row,
                    "_task_index_row": dict(target),
                    "_task_count": len(t_recs),
                    "_update_count": len(u_recs),
                }
            elif op_type == "seed_demo_data":
                e_ws = wb["Employees"]
                u_ws = wb["Users"]
                t_ws = wb["Tasks"]
                tu_ws = wb["TaskUpdates"]
                _, e_recs = sheet_to_records(e_ws)
                _, u_recs = sheet_to_records(u_ws)
                _, t_recs = sheet_to_records(t_ws)
                _, tu_recs = sheet_to_records(tu_ws)

                existing_emails = {str(r.get("Email", "")).strip().lower() for r in e_recs}
                existing_eids = {str(r.get("Employee ID", "")).strip() for r in e_recs}
                existing_usernames = {str(r.get("Username", "")).strip().lower() for r in u_recs}
                existing_tids = {str(r.get("Task ID", "")).strip() for r in t_recs}

                added_emps: List[Dict[str, Any]] = []
                added_users: List[Dict[str, Any]] = []
                added_tasks: List[Dict[str, Any]] = []
                skipped_usernames: List[str] = []

                emp_id_remap: Dict[str, str] = {}
                for row in payload.get("employees", []):
                    em = str(row.get("Email", "")).strip().lower()
                    eid = str(row.get("Employee ID", "")).strip()
                    if em in existing_emails or eid in existing_eids:
                        existing_match = next(
                            (r for r in e_recs if str(r.get("Email", "")).strip().lower() == em or str(r.get("Employee ID", "")).strip() == eid),
                            None,
                        )
                        if existing_match:
                            emp_id_remap[eid] = str(existing_match.get("Employee ID", ""))
                        continue
                    row_copy = dict(row)
                    mgr_ref = str(row_copy.get("Manager ID", "")).strip()
                    if mgr_ref and mgr_ref in emp_id_remap:
                        row_copy["Manager ID"] = emp_id_remap[mgr_ref]
                    e_recs.append(row_copy)
                    existing_emails.add(em)
                    existing_eids.add(eid)
                    emp_id_remap[eid] = eid
                    added_emps.append(row_copy)

                for urow in payload.get("users", []):
                    uname = str(urow.get("Username", "")).strip().lower()
                    if uname in existing_usernames:
                        skipped_usernames.append(uname)
                        continue
                    ucopy = dict(urow)
                    eref = str(ucopy.get("Employee ID", "")).strip()
                    if eref in emp_id_remap:
                        ucopy["Employee ID"] = emp_id_remap[eref]
                    if any(str(r.get("Employee ID", "")).strip() == ucopy["Employee ID"] for r in u_recs):
                        skipped_usernames.append(uname)
                        continue
                    u_recs.append(ucopy)
                    existing_usernames.add(uname)
                    added_users.append({k: v for k, v in ucopy.items() if k != "Password Hash"})

                for trow in payload.get("tasks", []):
                    tid = str(trow.get("Task ID", "")).strip()
                    if tid in existing_tids:
                        continue
                    tcopy = dict(trow)
                    eref = str(tcopy.get("Assigned Employee ID", "")).strip()
                    mref = str(tcopy.get("Assigned Manager ID", "")).strip()
                    if eref in emp_id_remap:
                        tcopy["Assigned Employee ID"] = emp_id_remap[eref]
                    if mref in emp_id_remap:
                        tcopy["Assigned Manager ID"] = emp_id_remap[mref]
                    t_recs.append(tcopy)
                    existing_tids.add(tid)
                    added_tasks.append(tcopy)
                    tu_recs.append(
                        {
                            "Update ID": new_update_id(),
                            "Task ID": tid,
                            "Employee ID": tcopy["Assigned Manager ID"],
                            "Previous Status": "",
                            "New Status": tcopy["Status"],
                            "Completion Percentage": tcopy["Completion Percentage"],
                            "Comment": sanitize_cell_text("Demo task seeded for workspace preview."),
                            "Updated Date": now,
                            "Author Role": "admin",
                        }
                    )

                replace_sheet_records(e_ws, DATA_WORKBOOK_SHEETS["Employees"], e_recs)
                replace_sheet_records(u_ws, DATA_WORKBOOK_SHEETS["Users"], u_recs)
                replace_sheet_records(t_ws, DATA_WORKBOOK_SHEETS["Tasks"], t_recs)
                replace_sheet_records(tu_ws, DATA_WORKBOOK_SHEETS["TaskUpdates"], tu_recs)

                result = {
                    "added_employees": len(added_emps),
                    "added_users": len(added_users),
                    "added_tasks": len(added_tasks),
                    "skipped_usernames": skipped_usernames,
                    "_task_index_rows": added_tasks,
                    "_employee_count": len(e_recs),
                    "_task_count": len(t_recs),
                    "_update_count": len(tu_recs),
                }
            else:
                raise ValueError(f"Unsupported operation type: {op_type}")

            if op_type != "record_login":
                op_ws.append([operation_id, op_type, target_record, "COMPLETED", now, now])

            # Ensure counts available for Master_Index sync
            if "_task_count" not in result:
                _, t_recs = sheet_to_records(wb["Tasks"])
                result["_task_count"] = len(t_recs)
            if "_update_count" not in result:
                _, u_recs = sheet_to_records(wb["TaskUpdates"])
                result["_update_count"] = len(u_recs)
            if "_employee_count" not in result:
                _, e_recs = sheet_to_records(wb["Employees"])
                result["_employee_count"] = len(e_recs)
            return result

        new_bytes, result = mutate_workbook_bytes(raw, DATA_WORKBOOK_SHEETS, _mutate)
        await self._upload_and_verify(drive_file_id, new_bytes, list(DATA_WORKBOOK_SHEETS.keys()))
        result["_workbook_size_bytes"] = len(new_bytes)
        return result

    async def _sync_master_index_after_write(
        self,
        *,
        wb_id: str,
        drive_file_id: str,
        op_type: str,
        result: Dict[str, Any],
    ) -> None:
        fid = self.system_files["master_index"]
        raw = await self._run_drive(self.drive.download_file, fid)
        now = utc_now_iso()
        task_rows: List[Dict[str, Any]] = []
        if result.get("_task_index_row"):
            task_rows.append(result["_task_index_row"])
        if result.get("_task_index_rows"):
            task_rows.extend(result["_task_index_rows"])
        wb_size = int(result.get("_workbook_size_bytes") or 0)

        def _mutate(wb: Any) -> None:
            wb_ws = wb["Workbooks"]
            _, wb_recs = sheet_to_records(wb_ws)
            for rec in wb_recs:
                if str(rec.get("WorkbookID", "")) == wb_id or str(rec.get("DriveFileID", "")) == drive_file_id:
                    rec["TaskCount"] = int(result.get("_task_count", rec.get("TaskCount") or 0))
                    rec["UpdateCount"] = int(result.get("_update_count", rec.get("UpdateCount") or 0))
                    rec["EmployeeCount"] = int(result.get("_employee_count", rec.get("EmployeeCount") or 0))
                    if wb_size:
                        rec["FileSizeBytes"] = wb_size
                    rec["LastUpdatedDate"] = now
                    for t_row in task_rows:
                        tdate = str(t_row.get("Created Date", ""))[:10]
                        if tdate:
                            cur_min = str(rec.get("MinTaskDate", "")).strip()[:10]
                            cur_max = str(rec.get("MaxTaskDate", "")).strip()[:10]
                            if not cur_min or tdate < cur_min:
                                rec["MinTaskDate"] = tdate
                            if not cur_max or tdate > cur_max:
                                rec["MaxTaskDate"] = tdate
                    break
            replace_sheet_records(wb_ws, MASTER_INDEX_SHEETS["Workbooks"], wb_recs)

            if task_rows:
                ix_ws = wb["TaskLocationIndex"]
                _, ix_recs = sheet_to_records(ix_ws)
                by_tid = {str(r.get("TaskID", "")): r for r in ix_recs}
                for t_row in task_rows:
                    tid = str(t_row.get("Task ID", ""))
                    entry = {
                        "TaskID": tid,
                        "WorkbookID": wb_id,
                        "DriveFileID": drive_file_id,
                        "AssignedEmployeeID": str(t_row.get("Assigned Employee ID", "")),
                        "AssignedManagerID": str(t_row.get("Assigned Manager ID", "")),
                        "Status": str(t_row.get("Status", "")),
                        "CreatedDate": str(t_row.get("Created Date", "")),
                        "UpdatedDate": now,
                    }
                    if tid in by_tid:
                        by_tid[tid].update(entry)
                    else:
                        ix_recs.append(entry)
                        by_tid[tid] = entry
                replace_sheet_records(ix_ws, MASTER_INDEX_SHEETS["TaskLocationIndex"], ix_recs)

        new_bytes, _ = mutate_workbook_bytes(raw, MASTER_INDEX_SHEETS, _mutate)
        await self._upload_and_verify(fid, new_bytes, list(MASTER_INDEX_SHEETS.keys()))

    # ------------------------------------------------------------------
    # Automatic & Manual Workbook Rotation
    # ------------------------------------------------------------------
    async def _maybe_auto_rotate(self, file_size_bytes: int, task_count: int) -> Optional[Dict[str, Any]]:
        cfg = await self.get_config(use_cache=True)
        rotate_mb = float(cfg.get("rotate_size_mb", get_settings().workbook_rotate_size_mb))
        rotate_max_tasks = int(float(cfg.get("rotate_max_tasks", get_settings().workbook_rotate_max_tasks)))
        size_mb = file_size_bytes / (1024 * 1024)
        if size_mb >= rotate_mb or task_count >= rotate_max_tasks:
            reason = (
                f"Auto-rotation triggered (size {size_mb:.2f} MB / threshold {rotate_mb:.2f} MB, "
                f"tasks {task_count} / threshold {rotate_max_tasks})."
            )
            return await self._perform_rotation(reason=reason)
        return None

    async def _perform_rotation(self, reason: str = "Manual rotation") -> Dict[str, Any]:
        """Archive the active workbook (never deletes data!) and create the next sequence workbook."""
        old_wb_id = self.active_workbook_id
        old_drive_id = self.active_workbook_drive_id
        old_name = self.active_workbook_name
        next_seq = self.active_sequence + 1
        new_wb_id = f"WB-{next_seq:03d}"
        new_name = f"Employee_Data_{next_seq:03d}.xlsx"
        archive_folder_name = f"Archive_{self.active_sequence:03d}"
        now = utc_now_iso()

        # Read old workbook so we preserve active Employees & Users in the new workbook
        old_raw = await self._run_drive(self.drive.download_file, old_drive_id)
        old_sheets = read_workbook_sheets(old_raw)
        employees = old_sheets.get("Employees", [])
        users = old_sheets.get("Users", [])
        old_tasks = old_sheets.get("Tasks", [])
        old_updates = old_sheets.get("TaskUpdates", [])

        # 1. Create Archives/Archive_NNN/ folder and move old workbook there
        archive_sub = await self._ensure_folder(archive_folder_name, self.folders["archives"])
        await self._run_drive(
            self.drive.move_file, old_drive_id, archive_sub["id"], self.folders["active_data"]
        )

        # 2. Create new active workbook carrying forward Employees & Users
        emp_rows = [[e.get(h, "") for h in DATA_WORKBOOK_SHEETS["Employees"]] for e in employees]
        usr_rows = [[u.get(h, "") for h in DATA_WORKBOOK_SHEETS["Users"]] for u in users]
        new_bytes = create_workbook_bytes(
            DATA_WORKBOOK_SHEETS,
            {"Employees": emp_rows, "Users": usr_rows, "Tasks": [], "TaskUpdates": [], "OperationLog": []},
        )
        new_meta = await self._run_drive(
            self.drive.create_xlsx_file, new_name, self.folders["active_data"], new_bytes
        )

        # 3. Register archived + new workbook in Master_Index.xlsx
        master_id = self.system_files["master_index"]
        master_raw = await self._run_drive(self.drive.download_file, master_id)

        def _mutate_master(wb: Any) -> None:
            f_ws = wb["Folders"]
            _, f_recs = sheet_to_records(f_ws)
            f_recs.append(
                {
                    "FolderKey": f"archive_{self.active_sequence:03d}",
                    "FolderName": archive_folder_name,
                    "DriveFolderID": archive_sub["id"],
                    "ParentFolderID": self.folders["archives"],
                    "CreatedDate": now,
                }
            )
            replace_sheet_records(f_ws, MASTER_INDEX_SHEETS["Folders"], f_recs)

            w_ws = wb["Workbooks"]
            _, w_recs = sheet_to_records(w_ws)
            for r in w_recs:
                if str(r.get("WorkbookID", "")) == old_wb_id:
                    r["Status"] = "ARCHIVED"
                    r["FolderID"] = archive_sub["id"]
                    r["FolderName"] = f"{ARCHIVES_FOLDER_NAME}/{archive_folder_name}"
                    r["ArchivedDate"] = now
                    r["TaskCount"] = len(old_tasks)
                    r["UpdateCount"] = len(old_updates)
                    r["EmployeeCount"] = len(employees)
                    r["FileSizeBytes"] = len(old_raw)
            w_recs.append(
                {
                    "WorkbookID": new_wb_id,
                    "FileName": new_name,
                    "DriveFileID": new_meta["id"],
                    "WorkbookType": "employee_data",
                    "FolderID": self.folders["active_data"],
                    "FolderName": ACTIVE_DATA_FOLDER_NAME,
                    "Status": "ACTIVE",
                    "Sequence": next_seq,
                    "TaskCount": 0,
                    "UpdateCount": 0,
                    "EmployeeCount": len(employees),
                    "FileSizeBytes": len(new_bytes),
                    "CreatedDate": now,
                    "LastUpdatedDate": now,
                    "ArchivedDate": "",
                    "MinTaskDate": "",
                    "MaxTaskDate": "",
                }
            )
            replace_sheet_records(w_ws, MASTER_INDEX_SHEETS["Workbooks"], w_recs)

            m_ws = wb["SystemMeta"]
            _, m_recs = sheet_to_records(m_ws)
            for m in m_recs:
                if m.get("Key") == "active_workbook_id":
                    m["Value"] = new_wb_id
                    m["UpdatedDate"] = now
                elif m.get("Key") == "next_sequence":
                    m["Value"] = str(next_seq + 1)
                    m["UpdatedDate"] = now
            replace_sheet_records(m_ws, MASTER_INDEX_SHEETS["SystemMeta"], m_recs)

        updated_master, _ = mutate_workbook_bytes(master_raw, MASTER_INDEX_SHEETS, _mutate_master)
        await self._upload_and_verify(master_id, updated_master, list(MASTER_INDEX_SHEETS.keys()))

        self.cache.invalidate(old_drive_id)
        self.active_workbook_id = new_wb_id
        self.active_workbook_drive_id = new_meta["id"]
        self.active_workbook_name = new_name
        self.active_sequence = next_seq

        event = {
            "rotated_at": now,
            "reason": reason,
            "archived_workbook": old_name,
            "archived_folder": f"{ARCHIVES_FOLDER_NAME}/{archive_folder_name}",
            "archived_task_count": len(old_tasks),
            "new_active_workbook": new_name,
            "new_active_workbook_id": new_wb_id,
            "new_active_drive_id": new_meta["id"],
            "note": "Old records were preserved permanently in Archives. All folders share your personal Google Drive storage quota.",
        }
        self.last_rotation_event = event
        await self.append_activity_log(
            "SYSTEM", "WORKBOOK_ROTATED", f"Rotated {old_name} -> {new_name}. Reason: {reason}"
        )
        return event

    # ------------------------------------------------------------------
    # Storage Status Summary (For Admin Console)
    # ------------------------------------------------------------------
    async def get_storage_status(self) -> Dict[str, Any]:
        cfg = await self.get_config(use_cache=True)
        warn_mb = float(cfg.get("warning_size_mb", get_settings().workbook_warning_size_mb))
        rotate_mb = float(cfg.get("rotate_size_mb", get_settings().workbook_rotate_size_mb))
        quota_warn_mb = float(cfg.get("quota_warning_mb", get_settings().drive_quota_warning_mb))
        quota_stop_mb = float(cfg.get("quota_stop_mb", get_settings().drive_quota_stop_mb))

        quota = await self.get_storage_quota(refresh=True)
        master = await self.read_master_index(use_cache=True)
        workbooks = master.get("Workbooks", [])
        journal = await self.read_journal_entries(use_cache=False)

        active_wb = next((w for w in workbooks if str(w.get("Status", "")).upper() == "ACTIVE"), None)
        active_size_mb = round(int(active_wb.get("FileSizeBytes") or 0) / (1024 * 1024), 3) if active_wb else 0.0

        warnings: List[str] = []
        free_mb = quota.get("free_mb")
        if free_mb is not None:
            if free_mb <= quota_stop_mb:
                warnings.append(
                    f"CRITICAL: Only {free_mb:.1f} MB free on Google Drive. Writes are paused to protect existing data."
                )
            elif free_mb <= quota_warn_mb:
                warnings.append(
                    f"WARNING: Google Drive storage is running low ({free_mb:.1f} MB free)."
                )
        if active_size_mb >= warn_mb:
            warnings.append(
                f"Active workbook is {active_size_mb:.2f} MB (warning threshold {warn_mb:.1f} MB; auto-rotate at {rotate_mb:.1f} MB)."
            )

        incomplete_journal = [
            j
            for j in journal
            if str(j.get("Status", "")).upper() in ("PENDING", "APPLYING", "FAILED_RETRYABLE", "NEEDS_ADMIN_ATTENTION", "FAILED")
        ]
        if incomplete_journal:
            warnings.append(f"{len(incomplete_journal)} operation journal record(s) require inspection or recovery.")

        return {
            "connected": self.is_connected,
            "initialized": self.is_initialized,
            "root_folder_id": self.folders.get("root", ""),
            "active_workbook": active_wb,
            "active_size_mb": active_size_mb,
            "workbooks": workbooks,
            "quota": quota,
            "quota_note": "All folders inside your personal Google Drive share the same account storage quota. Workbook rotation keeps individual Excel files fast and manageable — it does not add free storage capacity.",
            "thresholds": {
                "warning_size_mb": warn_mb,
                "rotate_size_mb": rotate_mb,
                "rotate_max_tasks": int(float(cfg.get("rotate_max_tasks", get_settings().workbook_rotate_max_tasks))),
                "quota_warning_mb": quota_warn_mb,
                "quota_stop_mb": quota_stop_mb,
            },
            "warnings": warnings,
            "queue": self.queue.status(),
            "cache": self.cache.stats(),
            "last_successful_write_at": self.last_successful_write_at,
            "last_recovery_report": self.last_recovery_report,
            "last_rotation_event": self.last_rotation_event,
            "journal_summary": {
                "total_entries": len(journal),
                "completed": sum(1 for j in journal if str(j.get("Status", "")).upper() == "COMPLETED"),
                "pending_or_attention": len(incomplete_journal),
                "attention_items": incomplete_journal[-25:],
            },
            "concurrency_note": (
                "Designed for ~50 employees using one single-writer backend instance (uvicorn --workers 1). "
                "Excel workbooks on Google Drive do not provide database-grade ACID transactions or multi-writer scaling."
            ),
        }


def compute_task_metrics(tasks: List[Dict[str, Any]]) -> Dict[str, int]:
    total = len(tasks)
    completed = 0
    in_progress = 0
    on_hold = 0
    not_started = 0
    overdue = 0
    for t in tasks:
        st = str(t.get("Status", "")).strip()
        if st == "Completed":
            completed += 1
        elif st == "In Progress":
            in_progress += 1
        elif st == "On Hold":
            on_hold += 1
        else:
            not_started += 1
        if is_overdue(t.get("Due Date"), st):
            overdue += 1
    pending = total - completed
    return {
        "total_tasks": total,
        "completed_tasks": completed,
        "pending_tasks": pending,
        "in_progress_tasks": in_progress,
        "on_hold_tasks": on_hold,
        "not_started_tasks": not_started,
        "overdue_tasks": overdue,
    }
