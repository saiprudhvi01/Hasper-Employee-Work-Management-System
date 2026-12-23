"""Controlled in-memory read cache for Google Drive Excel workbooks.

IMPORTANT:
- This cache is ONLY a short-TTL read optimization to reduce Google Drive API calls.
- It is NEVER treated as permanent storage.
- Every successful write invalidates the affected workbook entry immediately.
- Reads never silently serve invalidated data after a write.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional


@dataclass
class CacheEntry:
    sheets: Dict[str, List[Dict[str, Any]]]
    raw_size_bytes: int
    modified_time: str
    md5_checksum: str
    cached_at: float


class WorkbookReadCache:
    def __init__(self, ttl_seconds: int = 45, max_entries: int = 12) -> None:
        self._ttl = max(5, ttl_seconds)
        self._max_entries = max(3, max_entries)
        self._lock = threading.RLock()
        self._entries: Dict[str, CacheEntry] = {}

    def set_ttl(self, ttl_seconds: int) -> None:
        with self._lock:
            self._ttl = max(5, ttl_seconds)

    def get(self, file_id: str) -> Optional[CacheEntry]:
        with self._lock:
            entry = self._entries.get(file_id)
            if not entry:
                return None
            if (time.monotonic() - entry.cached_at) > self._ttl:
                self._entries.pop(file_id, None)
                return None
            return entry

    def set(
        self,
        file_id: str,
        sheets: Dict[str, List[Dict[str, Any]]],
        raw_size_bytes: int,
        modified_time: str = "",
        md5_checksum: str = "",
    ) -> None:
        with self._lock:
            if len(self._entries) >= self._max_entries and file_id not in self._entries:
                oldest_key = min(self._entries, key=lambda k: self._entries[k].cached_at)
                self._entries.pop(oldest_key, None)
            self._entries[file_id] = CacheEntry(
                sheets=sheets,
                raw_size_bytes=raw_size_bytes,
                modified_time=modified_time,
                md5_checksum=md5_checksum,
                cached_at=time.monotonic(),
            )

    def invalidate(self, file_id: str) -> None:
        with self._lock:
            self._entries.pop(file_id, None)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "entries": len(self._entries),
                "ttl_seconds": self._ttl,
                "max_entries": self._max_entries,
            }
