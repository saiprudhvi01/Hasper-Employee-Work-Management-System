"""Startup recovery manager backed by Operation_Journal.xlsx in Google Drive.

Recovery contract (honest, non-magical):
- On startup, inspect all journal rows with status PENDING, APPLYING, or FAILED_RETRYABLE.
- Download the target workbook and check its OperationLog sheet for the OperationID:
  * If PRESENT: the workbook upload already succeeded before the crash -> mark journal COMPLETED
    without applying the operation a second time.
  * If ABSENT and payload is safely replayable: replay once using the same OperationID, upload,
    verify, and mark journal COMPLETED.
  * If payload is missing/corrupt or replay fails: mark NEEDS_ADMIN_ATTENTION so Admin sees it.
- Remaining risk: if a process crashes *after* Drive accepts an upload but *before* the updated
  journal is saved, recovery detects the OperationID in OperationLog and reconciles it safely.
  However, if someone manually edits the Excel file in Google Drive and removes OperationLog rows,
  or runs multiple independent backend writer instances, duplicates could occur.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, List

logger = logging.getLogger(__name__)


class RecoveryManager:
    def __init__(self, storage: Any) -> None:
        self._storage = storage

    async def run_startup_recovery(self) -> Dict[str, Any]:
        """Inspect Operation_Journal.xlsx and reconcile incomplete operations."""
        if not self._storage.is_connected or not self._storage.is_initialized:
            return {"ran": False, "reason": "Google Drive storage not connected/initialized."}

        summary: Dict[str, Any] = {
            "ran": True,
            "checked": 0,
            "reconciled_already_applied": 0,
            "replayed_succeeded": 0,
            "needs_admin_attention": 0,
            "details": [],
        }

        try:
            journal_rows = await self._storage.read_journal_entries()
        except Exception as exc:
            logger.error("Failed to read Operation_Journal.xlsx during recovery: %s", exc)
            return {"ran": False, "error": str(exc)}

        pending_statuses = {"PENDING", "APPLYING", "FAILED_RETRYABLE"}
        incomplete = [r for r in journal_rows if str(r.get("Status", "")).upper() in pending_statuses]
        summary["checked"] = len(incomplete)

        for entry in incomplete:
            op_id = str(entry.get("OperationID", "")).strip()
            op_type = str(entry.get("OperationType", "")).strip()
            target_drive_id = str(entry.get("TargetDriveFileID", "")).strip()
            target_wb_id = str(entry.get("TargetWorkbookID", "")).strip()
            payload_raw = str(entry.get("PayloadJSON", "")).strip()
            attempts = int(entry.get("AttemptCount") or 0)

            if not op_id:
                continue

            try:
                # Step 1: Check whether OperationID already exists in target workbook OperationLog
                already_applied = False
                if target_drive_id and op_type != "update_config" and op_type != "rotate_workbook":
                    already_applied = await self._storage.operation_exists_in_workbook(target_drive_id, op_id)

                if already_applied:
                    await self._storage.mark_journal_status(
                        op_id,
                        status="COMPLETED",
                        error_message="Recovered on startup: already applied in OperationLog.",
                        increment_attempt=False,
                    )
                    summary["reconciled_already_applied"] += 1
                    summary["details"].append(
                        {"operation_id": op_id, "operation_type": op_type, "outcome": "already_applied_reconciled"}
                    )
                    continue

                # Step 2: Attempt safe replay only for replayable mutations with valid payload
                if not payload_raw or attempts >= 3 or op_type in ("rotate_workbook",):
                    reason = (
                        "Exceeded max retry attempts."
                        if attempts >= 3
                        else "Missing payload or non-idempotent rotation requires manual review."
                    )
                    await self._storage.mark_journal_status(
                        op_id,
                        status="NEEDS_ADMIN_ATTENTION",
                        error_message=reason,
                        increment_attempt=False,
                    )
                    summary["needs_admin_attention"] += 1
                    summary["details"].append(
                        {"operation_id": op_id, "operation_type": op_type, "outcome": "needs_admin_attention", "reason": reason}
                    )
                    continue

                payload = json.loads(payload_raw)
                await self._storage.replay_operation(
                    operation_id=op_id,
                    op_type=op_type,
                    payload=payload,
                    target_workbook_id=target_wb_id,
                    target_drive_file_id=target_drive_id,
                )
                summary["replayed_succeeded"] += 1
                summary["details"].append(
                    {"operation_id": op_id, "operation_type": op_type, "outcome": "replayed_succeeded"}
                )
            except Exception as exc:
                logger.exception("Recovery failed for operation %s (%s)", op_id, op_type)
                try:
                    await self._storage.mark_journal_status(
                        op_id,
                        status="NEEDS_ADMIN_ATTENTION",
                        error_message=f"Recovery error: {exc}",
                        increment_attempt=True,
                    )
                except Exception:
                    pass
                summary["needs_admin_attention"] += 1
                summary["details"].append(
                    {"operation_id": op_id, "operation_type": op_type, "outcome": "needs_admin_attention", "reason": str(exc)}
                )

        self._storage.last_recovery_report = summary
        return summary
