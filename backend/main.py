"""FastAPI entrypoint for Employee Work Management System.

Run in production with ONE worker process (single-writer constraint for Excel/Drive storage):
    uvicorn backend.main:app --host 0.0.0.0 --port $PORT --workers 1
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from backend.api import admin_routes, auth_routes, portal_routes, report_routes, setup_routes, task_routes
from backend.config import get_settings
from backend.recovery.manager import RecoveryManager
from backend.storage.engine import DriveExcelStorage

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


def create_app(storage_override: DriveExcelStorage | None = None) -> FastAPI:
    settings = get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        storage: DriveExcelStorage = storage_override or DriveExcelStorage()
        app.state.storage = storage
        await storage.start()

        if settings.is_production and not settings.jwt_secret_is_configured:
            logger.warning(
                "JWT_SECRET is not set in production! Sessions will be invalidated on restart. "
                "Set a strong random JWT_SECRET in Render Environment Variables."
            )

        if storage.is_connected:
            try:
                found = await storage.try_discover_existing()
                if found:
                    logger.info("Discovered Google Drive storage: active workbook = %s", storage.active_workbook_name)
                    report = await RecoveryManager(storage).run_startup_recovery()
                    logger.info("Startup recovery report: %s", report)
                else:
                    logger.info("Google Drive connected, awaiting initial folder/workbook setup.")
            except Exception as exc:
                logger.error("Startup Google Drive check failed: %s", exc)
                storage.last_error = str(exc)
        else:
            logger.info("Google Drive OAuth not yet configured. Visit /setup.html to connect.")

        yield
        await storage.stop()

    app = FastAPI(
        title=settings.app_name,
        version="1.0.0",
        description="Employee Work Management System backed exclusively by Excel (.xlsx) workbooks in Google Drive.",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins(),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Idempotency-Key"],
        expose_headers=["Content-Disposition"],
    )

    @app.get("/api/health", tags=["Health"])
    async def health() -> JSONResponse:
        storage: DriveExcelStorage = app.state.storage
        status_label = "healthy"
        if not storage.is_connected:
            status_label = "awaiting_google_oauth"
        elif not storage.is_initialized:
            status_label = "awaiting_initialization"
        elif storage.last_error:
            status_label = "degraded"

        body: Dict[str, Any] = {
            "status": status_label,
            "service": settings.app_name,
            "storage_backend": "google_drive_excel_only",
            "drive_connected": storage.is_connected,
            "drive_initialized": storage.is_initialized,
            "active_workbook": storage.active_workbook_name or None,
            "single_writer_queue": storage.queue.status(),
            "last_successful_write_at": storage.last_successful_write_at,
        }
        if storage.last_error:
            body["warning"] = storage.last_error
        return JSONResponse(status_code=200, content=body)

    app.include_router(setup_routes.router)
    app.include_router(auth_routes.router)
    app.include_router(admin_routes.router)
    app.include_router(task_routes.router)
    app.include_router(portal_routes.router)
    app.include_router(report_routes.router)

    # Serve frontend static files from the same FastAPI service (single-service deployment)
    # Mounted AFTER all /api routers so API endpoints always take priority.
    frontend_dir = Path(__file__).resolve().parent.parent / "frontend"
    if frontend_dir.exists():
        app.mount("/", StaticFiles(directory=str(frontend_dir), html=True), name="frontend")

    return app


app = create_app()
