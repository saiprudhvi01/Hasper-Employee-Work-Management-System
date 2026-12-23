"""Workbook schemas and exact column layouts for all Google Drive Excel files."""

from __future__ import annotations

from typing import Dict, List

ROOT_FOLDER_NAME = "Employee_Work_Management"
SYSTEM_FOLDER_NAME = "System"
ACTIVE_DATA_FOLDER_NAME = "Active_Data"
ARCHIVES_FOLDER_NAME = "Archives"

MASTER_INDEX_FILE = "Master_Index.xlsx"
STORAGE_CONFIG_FILE = "Storage_Config.xlsx"
OPERATION_JOURNAL_FILE = "Operation_Journal.xlsx"
ACTIVITY_LOG_FILE = "Activity_Log.xlsx"

# --- System Workbooks ---
MASTER_INDEX_SHEETS: Dict[str, List[str]] = {
    "Folders": ["FolderKey", "FolderName", "DriveFolderID", "ParentFolderID", "CreatedDate"],
    "Workbooks": [
        "WorkbookID",
        "FileName",
        "DriveFileID",
        "WorkbookType",
        "FolderID",
        "FolderName",
        "Status",
        "Sequence",
        "TaskCount",
        "UpdateCount",
        "EmployeeCount",
        "FileSizeBytes",
        "CreatedDate",
        "LastUpdatedDate",
        "ArchivedDate",
        "MinTaskDate",
        "MaxTaskDate",
    ],
    "TaskLocationIndex": [
        "TaskID",
        "WorkbookID",
        "DriveFileID",
        "AssignedEmployeeID",
        "AssignedManagerID",
        "Status",
        "CreatedDate",
        "UpdatedDate",
    ],
    "SystemMeta": ["Key", "Value", "UpdatedDate"],
}

STORAGE_CONFIG_SHEETS: Dict[str, List[str]] = {
    "Config": ["Key", "Value", "Description", "UpdatedDate"],
}

OPERATION_JOURNAL_SHEETS: Dict[str, List[str]] = {
    "Journal": [
        "OperationID",
        "IdempotencyKey",
        "OperationType",
        "TargetWorkbookID",
        "TargetDriveFileID",
        "TargetRecord",
        "ActorUserID",
        "Status",
        "PayloadJSON",
        "AttemptCount",
        "ErrorMessage",
        "CreatedDate",
        "UpdatedDate",
        "CompletedDate",
    ]
}

ACTIVITY_LOG_SHEETS: Dict[str, List[str]] = {
    "ActivityLog": [
        "Activity ID",
        "User ID",
        "Action",
        "Description",
        "Timestamp",
    ]
}

# --- Main Employee Data Workbook (Rotated when threshold reached) ---
DATA_WORKBOOK_SHEETS: Dict[str, List[str]] = {
    "Employees": [
        "Employee ID",
        "Full Name",
        "Email",
        "Phone",
        "Department",
        "Designation",
        "Manager ID",
        "Joining Date",
        "Account Status",
        "Created Date",
    ],
    "Users": [
        "User ID",
        "Employee ID",
        "Username",
        "Password Hash",
        "Role",
        "Account Status",
        "Created Date",
        "Last Login",
        "Token Version",
    ],
    "Tasks": [
        "Task ID",
        "Task Title",
        "Description",
        "Assigned Employee ID",
        "Assigned Manager ID",
        "Priority",
        "Start Date",
        "Due Date",
        "Status",
        "Completion Percentage",
        "Created Date",
        "Updated Date",
        "Employee Comments",
        "Manager Comments",
    ],
    "TaskUpdates": [
        "Update ID",
        "Task ID",
        "Employee ID",
        "Previous Status",
        "New Status",
        "Completion Percentage",
        "Comment",
        "Updated Date",
        "Author Role",
    ],
    "OperationLog": [
        "Operation ID",
        "Operation Type",
        "Target Record",
        "Status",
        "Created Date",
        "Completed Date",
    ],
}

# Column width hints (kept clean and lightweight — no heavy styling bloat)
COLUMN_WIDTH_HINTS: Dict[str, int] = {
    "Description": 42,
    "Comment": 38,
    "Employee Comments": 34,
    "Manager Comments": 34,
    "Task Title": 30,
    "PayloadJSON": 36,
    "ErrorMessage": 34,
    "Password Hash": 26,
    "Email": 28,
    "Full Name": 24,
    "DriveFileID": 28,
    "DriveFolderID": 28,
    "TargetDriveFileID": 28,
    "ParentFolderID": 28,
    "FolderID": 28,
}

DATE_COLUMN_KEYWORDS = ("Date", "Timestamp", "Last Login")
