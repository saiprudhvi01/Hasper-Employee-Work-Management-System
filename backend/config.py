"""Environment-backed application configuration.

No secrets are hardcoded. All credentials are read from environment variables.
"""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field
from typing import List

from dotenv import load_dotenv

load_dotenv(override=False)


def _parse_origins(raw: str) -> List[str]:
    origins = [o.strip().rstrip("/") for o in raw.split(",") if o.strip()]
    return origins


def _get_float(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _get_int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


@dataclass
class Settings:
    app_env: str = field(default_factory=lambda: os.getenv("APP_ENV", "development").strip().lower())
    app_name: str = field(
        default_factory=lambda: os.getenv("APP_NAME", "Employee Work Management System").strip()
    )
    frontend_origins: List[str] = field(
        default_factory=lambda: _parse_origins(
            os.getenv(
                "FRONTEND_ORIGINS",
                "https://hasper-employee-work-management-system.onrender.com,http://localhost:5500,http://127.0.0.1:5500,http://localhost:8000",
            )
        )
    )

    jwt_secret: str = field(default_factory=lambda: os.getenv("JWT_SECRET", "").strip())
    jwt_algorithm: str = field(default_factory=lambda: os.getenv("JWT_ALGORITHM", "HS256").strip())
    jwt_expire_minutes: int = field(default_factory=lambda: _get_int("JWT_EXPIRE_MINUTES", 480))

    setup_token: str = field(default_factory=lambda: os.getenv("SETUP_TOKEN", "").strip())

    login_max_attempts: int = field(default_factory=lambda: _get_int("LOGIN_MAX_ATTEMPTS", 5))
    login_window_seconds: int = field(default_factory=lambda: _get_int("LOGIN_WINDOW_SECONDS", 900))

    google_client_id: str = field(default_factory=lambda: os.getenv("GOOGLE_CLIENT_ID", "").strip())
    google_client_secret: str = field(default_factory=lambda: os.getenv("GOOGLE_CLIENT_SECRET", "").strip())
    google_redirect_uri: str = field(
        default_factory=lambda: os.getenv(
            "GOOGLE_REDIRECT_URI",
            "https://hasper-employee-work-management-system.onrender.com/api/setup/oauth/callback"
            if os.getenv("APP_ENV", "development").strip().lower() == "production"
            else "http://localhost:8000/api/setup/oauth/callback",
        ).strip()
    )
    google_refresh_token: str = field(default_factory=lambda: os.getenv("GOOGLE_REFRESH_TOKEN", "").strip())
    drive_root_folder_id: str = field(default_factory=lambda: os.getenv("DRIVE_ROOT_FOLDER_ID", "").strip())

    workbook_warning_size_mb: float = field(default_factory=lambda: _get_float("WORKBOOK_WARNING_SIZE_MB", 35.0))
    workbook_rotate_size_mb: float = field(default_factory=lambda: _get_float("WORKBOOK_ROTATE_SIZE_MB", 40.0))
    workbook_rotate_max_tasks: int = field(default_factory=lambda: _get_int("WORKBOOK_ROTATE_MAX_TASKS", 15000))
    drive_quota_warning_mb: float = field(default_factory=lambda: _get_float("DRIVE_QUOTA_WARNING_MB", 500.0))
    drive_quota_stop_mb: float = field(default_factory=lambda: _get_float("DRIVE_QUOTA_STOP_MB", 100.0))
    cache_ttl_seconds: int = field(default_factory=lambda: _get_int("CACHE_TTL_SECONDS", 45))
    drive_api_max_retries: int = field(default_factory=lambda: _get_int("DRIVE_API_MAX_RETRIES", 4))

    # Minimum necessary Google Drive scope: app can only access files/folders it created.
    google_scopes: List[str] = field(default_factory=lambda: ["https://www.googleapis.com/auth/drive.file"])

    # Generated only if JWT_SECRET is omitted in development; production warns loudly.
    _ephemeral_jwt_secret: str = field(default_factory=lambda: secrets.token_urlsafe(48), repr=False)

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def effective_jwt_secret(self) -> str:
        if self.jwt_secret and self.jwt_secret != "replace-with-a-long-random-secret-key":
            return self.jwt_secret
        return self._ephemeral_jwt_secret

    @property
    def jwt_secret_is_configured(self) -> bool:
        return bool(self.jwt_secret and self.jwt_secret != "replace-with-a-long-random-secret-key")

    @property
    def google_oauth_configured(self) -> bool:
        return bool(
            self.google_client_id
            and self.google_client_secret
            and "your-google-client-id" not in self.google_client_id
            and self.google_client_secret != "your-google-client-secret"
        )

    @property
    def google_refresh_token_configured(self) -> bool:
        return bool(self.google_refresh_token)

    def cors_origins(self) -> List[str]:
        origins = list(self.frontend_origins)
        if not self.is_production:
            for dev in ("http://localhost:5500", "http://127.0.0.1:5500", "http://localhost:8000", "http://127.0.0.1:8000", "http://localhost:3000"):
                if dev not in origins:
                    origins.append(dev)
        return origins


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings


def reload_settings() -> Settings:
    global _settings
    _settings = Settings()
    return _settings
