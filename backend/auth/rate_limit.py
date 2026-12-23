"""In-memory sliding-window login rate limiter.

Note: Ephemeral security control only (not application data storage).
Resets on backend restart; acceptable for a single Render backend instance.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from typing import Deque, Dict, Tuple

from backend.config import get_settings


class LoginRateLimiter:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._failures: Dict[str, Deque[float]] = defaultdict(deque)

    def _prune(self, dq: Deque[float], now: float, window: int) -> None:
        cutoff = now - window
        while dq and dq[0] < cutoff:
            dq.popleft()

    def _key(self, ip: str, username: str) -> str:
        return f"{ip}|{(username or '').strip().lower()}"

    def check(self, ip: str, username: str) -> Tuple[bool, int]:
        """Return (allowed, retry_after_seconds)."""
        settings = get_settings()
        max_attempts = settings.login_max_attempts
        window = settings.login_window_seconds
        now = time.monotonic()
        with self._lock:
            for k in (self._key(ip, username), f"ip|{ip}"):
                dq = self._failures[k]
                self._prune(dq, now, window)
                limit = max_attempts if not k.startswith("ip|") else max_attempts * 4
                if len(dq) >= limit:
                    retry_after = max(1, int(window - (now - dq[0])))
                    return False, retry_after
        return True, 0

    def record_failure(self, ip: str, username: str) -> None:
        now = time.monotonic()
        with self._lock:
            self._failures[self._key(ip, username)].append(now)
            self._failures[f"ip|{ip}"].append(now)

    def clear(self, ip: str, username: str) -> None:
        with self._lock:
            self._failures.pop(self._key(ip, username), None)


login_rate_limiter = LoginRateLimiter()
