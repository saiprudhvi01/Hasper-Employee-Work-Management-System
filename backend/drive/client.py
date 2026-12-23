"""Google Drive API v3 client with retries, quota inspection, and in-memory I/O.

Never writes application data to the local filesystem.
"""

from __future__ import annotations

import io
import random
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Protocol, TypeVar

import google_auth_httplib2
import httplib2
from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request as GoogleAuthRequest
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaIoBaseDownload, MediaIoBaseUpload

from backend.config import get_settings

FOLDER_MIME = "application/vnd.google-apps.folder"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_HTTP_TIMEOUT_SECONDS = 30

T = TypeVar("T")


class DriveError(Exception):
    """Base error for Google Drive operations."""


class DriveAuthError(DriveError):
    """Raised when OAuth authorization is missing, expired, or revoked."""


class DriveQuotaError(DriveError):
    """Raised when Google Drive storage quota is exhausted or critically low."""


class DriveAPIError(DriveError):
    """Raised on non-recoverable Drive API failures."""


class DriveClientProtocol(Protocol):
    def get_storage_quota(self) -> Dict[str, Any]: ...
    def find_folder(self, name: str, parent_id: Optional[str] = None) -> Optional[Dict[str, Any]]: ...
    def create_folder(self, name: str, parent_id: Optional[str] = None) -> Dict[str, Any]: ...
    def find_file(self, name: str, parent_id: str) -> Optional[Dict[str, Any]]: ...
    def list_children(self, parent_id: str, mime_type: Optional[str] = None) -> List[Dict[str, Any]]: ...
    def get_file_metadata(self, file_id: str) -> Dict[str, Any]: ...
    def create_xlsx_file(self, name: str, parent_id: str, content: bytes) -> Dict[str, Any]: ...
    def download_file(self, file_id: str) -> bytes: ...
    def update_xlsx_file(self, file_id: str, content: bytes, new_name: Optional[str] = None) -> Dict[str, Any]: ...
    def move_file(self, file_id: str, new_parent_id: str, old_parent_id: Optional[str] = None) -> Dict[str, Any]: ...


def _is_retryable_http_status(status: int) -> bool:
    return status in (429, 500, 502, 503, 504)


def _escape_drive_query_value(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


class GoogleDriveClient:
    """Thread-safe Google Drive API v3 wrapper using OAuth 2.0 refresh token."""

    def __init__(self, refresh_token: Optional[str] = None) -> None:
        settings = get_settings()
        self._client_id = settings.google_client_id
        self._client_secret = settings.google_client_secret
        self._scopes = settings.google_scopes
        self._max_retries = max(1, settings.drive_api_max_retries)
        self._refresh_token = (refresh_token or settings.google_refresh_token).strip()
        self._lock = threading.RLock()
        self._creds: Optional[Credentials] = None
        self._service: Any = None

    def set_refresh_token(self, refresh_token: str) -> None:
        with self._lock:
            self._refresh_token = refresh_token.strip()
            self._creds = None
            self._service = None

    @property
    def has_refresh_token(self) -> bool:
        return bool(self._refresh_token)

    def _get_service(self) -> Any:
        # Caller holds self._lock (RLock). googleapiclient/httplib2 is NOT thread-safe,
        # so serializing access avoids SSL corruption/segfaults and keeps RAM low on Render Free.
        if not self._refresh_token:
            raise DriveAuthError(
                "Google Drive refresh token is not configured. Please authorize your Google account."
            )
        if not self._client_id or not self._client_secret:
            raise DriveAuthError(
                "Google OAuth client ID/secret are not configured in environment variables."
            )
        if self._creds is None:
            self._creds = Credentials(
                token=None,
                refresh_token=self._refresh_token,
                token_uri="https://oauth2.googleapis.com/token",
                client_id=self._client_id,
                client_secret=self._client_secret,
                scopes=self._scopes,
            )
        try:
            if not self._creds.valid:
                self._creds.refresh(GoogleAuthRequest())
        except RefreshError as exc:
            raise DriveAuthError(
                "Google Drive authorization expired or was revoked. "
                "If your OAuth consent screen is in Testing mode, refresh tokens expire after 7 days. "
                "Please reconnect your Google account."
            ) from exc
        except Exception as exc:
            raise DriveAPIError(f"Failed to refresh Google OAuth token: {exc}") from exc

        if self._service is None:
            authed_http = google_auth_httplib2.AuthorizedHttp(
                self._creds, http=httplib2.Http(timeout=_HTTP_TIMEOUT_SECONDS)
            )
            self._service = build("drive", "v3", http=authed_http, cache_discovery=False)
        return self._service

    def _execute(self, fn: Callable[[Any], T]) -> T:
        last_exc: Optional[Exception] = None
        for attempt in range(self._max_retries):
            try:
                with self._lock:
                    service = self._get_service()
                    return fn(service)
            except (DriveAuthError, DriveQuotaError):
                raise
            except RefreshError as exc:
                raise DriveAuthError(
                    "Google Drive authorization expired or was revoked. Please reconnect your Google account."
                ) from exc
            except HttpError as exc:
                status = getattr(exc.resp, "status", 500)
                content_text = (exc.content or b"").decode("utf-8", errors="ignore").lower()
                if status in (401,):
                    # Reset credentials once and retry if token just expired
                    with self._lock:
                        self._creds = None
                        self._service = None
                    if attempt == 0:
                        continue
                    raise DriveAuthError(
                        "Google Drive returned 401 Unauthorized. Please reconnect your Google account."
                    ) from exc
                if status == 403 and ("storagequotaexceeded" in content_text or "quota" in content_text and "storage" in content_text):
                    raise DriveQuotaError(
                        "Your personal Google Drive storage quota is full. Free up space before making changes."
                    ) from exc
                if _is_retryable_http_status(status) and attempt < self._max_retries - 1:
                    delay = (2 ** attempt) * 0.6 + random.uniform(0.05, 0.35)
                    time.sleep(delay)
                    last_exc = exc
                    continue
                raise DriveAPIError(f"Google Drive API error (HTTP {status}): {exc}") from exc
            except (OSError, TimeoutError, ConnectionError, httplib2.HttpLib2Error) as exc:
                # Recreate HTTP connection cleanly on broken socket/SSL errors
                with self._lock:
                    self._service = None
                if attempt < self._max_retries - 1:
                    delay = (2 ** attempt) * 0.6 + random.uniform(0.05, 0.35)
                    time.sleep(delay)
                    last_exc = exc
                    continue
                raise DriveAPIError(f"Network error communicating with Google Drive: {exc}") from exc
        raise DriveAPIError(f"Google Drive request failed after retries: {last_exc}")

    def get_storage_quota(self) -> Dict[str, Any]:
        def _run(svc: Any) -> Dict[str, Any]:
            res = svc.about().get(fields="storageQuota,user(displayName,emailAddress)").execute()
            quota = res.get("storageQuota", {})
            user = res.get("user", {})
            limit = int(quota["limit"]) if quota.get("limit") is not None else None
            usage = int(quota.get("usage", 0))
            usage_in_drive = int(quota.get("usageInDrive", 0))
            usage_in_trash = int(quota.get("usageInDriveTrash", 0))
            free = (limit - usage) if limit is not None else None
            return {
                "limit_bytes": limit,
                "usage_bytes": usage,
                "usage_in_drive_bytes": usage_in_drive,
                "usage_in_trash_bytes": usage_in_trash,
                "free_bytes": free,
                "limit_mb": round(limit / (1024 * 1024), 2) if limit is not None else None,
                "usage_mb": round(usage / (1024 * 1024), 2),
                "free_mb": round(free / (1024 * 1024), 2) if free is not None else None,
                "account_email": user.get("emailAddress", ""),
                "account_name": user.get("displayName", ""),
            }

        return self._execute(_run)

    def find_folder(self, name: str, parent_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        escaped = _escape_drive_query_value(name)
        q_parts = [f"mimeType = '{FOLDER_MIME}'", f"name = '{escaped}'", "trashed = false"]
        if parent_id:
            q_parts.append(f"'{_escape_drive_query_value(parent_id)}' in parents")
        query = " and ".join(q_parts)

        def _run(svc: Any) -> Optional[Dict[str, Any]]:
            res = (
                svc.files()
                .list(q=query, spaces="drive", pageSize=5, fields="files(id,name,parents,createdTime,modifiedTime)")
                .execute()
            )
            files = res.get("files", [])
            return files[0] if files else None

        return self._execute(_run)

    def create_folder(self, name: str, parent_id: Optional[str] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {"name": name, "mimeType": FOLDER_MIME}
        if parent_id:
            body["parents"] = [parent_id]

        def _run(svc: Any) -> Dict[str, Any]:
            return (
                svc.files()
                .create(body=body, fields="id,name,parents,createdTime,modifiedTime")
                .execute()
            )

        return self._execute(_run)

    def find_file(self, name: str, parent_id: str) -> Optional[Dict[str, Any]]:
        escaped = _escape_drive_query_value(name)
        query = (
            f"name = '{escaped}' and '{_escape_drive_query_value(parent_id)}' in parents "
            "and trashed = false and mimeType != 'application/vnd.google-apps.folder'"
        )

        def _run(svc: Any) -> Optional[Dict[str, Any]]:
            res = (
                svc.files()
                .list(
                    q=query,
                    spaces="drive",
                    pageSize=5,
                    fields="files(id,name,size,parents,md5Checksum,version,modifiedTime,mimeType)",
                )
                .execute()
            )
            files = res.get("files", [])
            return files[0] if files else None

        return self._execute(_run)

    def list_children(self, parent_id: str, mime_type: Optional[str] = None) -> List[Dict[str, Any]]:
        q_parts = [f"'{_escape_drive_query_value(parent_id)}' in parents", "trashed = false"]
        if mime_type:
            q_parts.append(f"mimeType = '{mime_type}'")
        query = " and ".join(q_parts)

        def _run(svc: Any) -> List[Dict[str, Any]]:
            items: List[Dict[str, Any]] = []
            page_token: Optional[str] = None
            while True:
                res = (
                    svc.files()
                    .list(
                        q=query,
                        spaces="drive",
                        pageSize=100,
                        pageToken=page_token,
                        fields="nextPageToken,files(id,name,size,parents,md5Checksum,version,modifiedTime,mimeType)",
                    )
                    .execute()
                )
                items.extend(res.get("files", []))
                page_token = res.get("nextPageToken")
                if not page_token:
                    break
            return items

        return self._execute(_run)

    def get_file_metadata(self, file_id: str) -> Dict[str, Any]:
        def _run(svc: Any) -> Dict[str, Any]:
            return (
                svc.files()
                .get(
                    fileId=file_id,
                    fields="id,name,size,parents,md5Checksum,version,modifiedTime,mimeType,trashed",
                )
                .execute()
            )

        return self._execute(_run)

    def create_xlsx_file(self, name: str, parent_id: str, content: bytes) -> Dict[str, Any]:
        body = {"name": name, "parents": [parent_id], "mimeType": XLSX_MIME}
        resumable = len(content) > 4 * 1024 * 1024

        def _run(svc: Any) -> Dict[str, Any]:
            media = MediaIoBaseUpload(io.BytesIO(content), mimetype=XLSX_MIME, resumable=resumable)
            return (
                svc.files()
                .create(
                    body=body,
                    media_body=media,
                    fields="id,name,size,parents,md5Checksum,version,modifiedTime,mimeType",
                )
                .execute()
            )

        return self._execute(_run)

    def download_file(self, file_id: str) -> bytes:
        def _run(svc: Any) -> bytes:
            request = svc.files().get_media(fileId=file_id)
            buf = io.BytesIO()
            downloader = MediaIoBaseDownload(buf, request, chunksize=4 * 1024 * 1024)
            done = False
            while not done:
                _, done = downloader.next_chunk()
            return buf.getvalue()

        return self._execute(_run)

    def update_xlsx_file(self, file_id: str, content: bytes, new_name: Optional[str] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {}
        if new_name:
            body["name"] = new_name
        resumable = len(content) > 4 * 1024 * 1024

        def _run(svc: Any) -> Dict[str, Any]:
            media = MediaIoBaseUpload(io.BytesIO(content), mimetype=XLSX_MIME, resumable=resumable)
            return (
                svc.files()
                .update(
                    fileId=file_id,
                    body=body,
                    media_body=media,
                    fields="id,name,size,parents,md5Checksum,version,modifiedTime,mimeType",
                )
                .execute()
            )

        return self._execute(_run)

    def move_file(self, file_id: str, new_parent_id: str, old_parent_id: Optional[str] = None) -> Dict[str, Any]:
        def _run(svc: Any) -> Dict[str, Any]:
            prev_parents = old_parent_id
            if not prev_parents:
                meta = svc.files().get(fileId=file_id, fields="parents").execute()
                prev_parents = ",".join(meta.get("parents", []))
            return (
                svc.files()
                .update(
                    fileId=file_id,
                    addParents=new_parent_id,
                    removeParents=prev_parents or None,
                    fields="id,name,size,parents,md5Checksum,version,modifiedTime,mimeType",
                )
                .execute()
            )

        return self._execute(_run)
