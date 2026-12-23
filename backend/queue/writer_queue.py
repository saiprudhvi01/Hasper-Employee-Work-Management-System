"""Single-writer asyncio queue for Google Drive Excel write operations.

Important architectural constraint:
- Must run in ONE backend worker process (uvicorn --workers 1) and ONE Render instance.
- Serializes all writes so two concurrent HTTP requests NEVER overwrite the same .xlsx file.
- Prevents duplicate execution for identical idempotency keys within the process window.
- Callers await their specific Future and receive success ONLY after Drive upload & verification.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, Optional, Tuple


@dataclass
class WriteJob:
    operation_id: str
    idempotency_key: str
    label: str
    coro_factory: Callable[[], Awaitable[Any]]
    future: asyncio.Future[Any]
    enqueued_at: float = field(default_factory=time.monotonic)


class SingleWriterQueue:
    def __init__(self, max_recent_keys: int = 500, recent_key_ttl_seconds: int = 300) -> None:
        self._queue: asyncio.Queue[WriteJob] = asyncio.Queue()
        self._worker_task: Optional[asyncio.Task[None]] = None
        self._started = False
        self._active_job: Optional[Dict[str, Any]] = None
        self._processed_count = 0
        self._failed_count = 0
        self._last_completed_at: Optional[str] = None
        self._recent_keys: Dict[str, Tuple[float, Any]] = {}
        self._inflight_futures: Dict[str, asyncio.Future[Any]] = {}
        self._max_recent_keys = max_recent_keys
        self._recent_key_ttl = recent_key_ttl_seconds

    async def start(self) -> None:
        if self._started and self._worker_task and not self._worker_task.done():
            return
        self._started = True
        self._worker_task = asyncio.create_task(self._worker_loop(), name="excel-single-writer")

    async def stop(self) -> None:
        self._started = False
        if self._worker_task:
            self._worker_task.cancel()
            try:
                await self._worker_task
            except asyncio.CancelledError:
                pass
            self._worker_task = None

    def _prune_recent(self) -> None:
        now = time.monotonic()
        expired = [k for k, (ts, _) in self._recent_keys.items() if (now - ts) > self._recent_key_ttl]
        for k in expired:
            self._recent_keys.pop(k, None)
        while len(self._recent_keys) > self._max_recent_keys:
            oldest = min(self._recent_keys, key=lambda k: self._recent_keys[k][0])
            self._recent_keys.pop(oldest, None)

    async def submit(
        self,
        *,
        operation_id: str,
        label: str,
        coro_factory: Callable[[], Awaitable[Any]],
        idempotency_key: str = "",
    ) -> Any:
        if not self._started or self._worker_task is None or self._worker_task.done():
            await self.start()

        self._prune_recent()
        if idempotency_key:
            cached = self._recent_keys.get(idempotency_key)
            if cached is not None:
                return cached[1]
            inflight = self._inflight_futures.get(idempotency_key)
            if inflight is not None and not inflight.done():
                return await asyncio.shield(inflight)

        loop = asyncio.get_running_loop()
        fut: asyncio.Future[Any] = loop.create_future()
        if idempotency_key:
            self._inflight_futures[idempotency_key] = fut

        job = WriteJob(
            operation_id=operation_id,
            idempotency_key=idempotency_key,
            label=label,
            coro_factory=coro_factory,
            future=fut,
        )
        await self._queue.put(job)
        return await fut

    async def _worker_loop(self) -> None:
        while True:
            job = await self._queue.get()
            self._active_job = {
                "operation_id": job.operation_id,
                "label": job.label,
                "started_at": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()),
            }
            try:
                result = await job.coro_factory()
                self._processed_count += 1
                self._last_completed_at = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())
                if job.idempotency_key:
                    self._recent_keys[job.idempotency_key] = (time.monotonic(), result)
                if not job.future.done():
                    job.future.set_result(result)
            except Exception as exc:
                self._failed_count += 1
                if not job.future.done():
                    job.future.set_exception(exc)
            finally:
                if job.idempotency_key:
                    self._inflight_futures.pop(job.idempotency_key, None)
                self._active_job = None
                self._queue.task_done()

    def status(self) -> Dict[str, Any]:
        return {
            "running": bool(self._started and self._worker_task and not self._worker_task.done()),
            "queue_depth": self._queue.qsize(),
            "active_job": self._active_job,
            "processed_count": self._processed_count,
            "failed_count": self._failed_count,
            "last_completed_at": self._last_completed_at,
            "single_writer_mode": True,
        }
