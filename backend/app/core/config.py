"""Application configuration.

All configuration comes from environment variables (manifest section 4:
"Variables de entorno para toda la configuración, nunca valores hardcodeados").
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Annotated

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
PROJECT_ROOT = BACKEND_DIR.parent


class Settings(BaseSettings):
    """Runtime settings loaded from the environment (and `.env` in dev)."""

    model_config = SettingsConfigDict(
        env_file=(PROJECT_ROOT / ".env", BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Application
    app_env: str = "dev"
    app_name: str = "SIGEMI"
    api_v1_prefix: str = "/api/v1"

    # Security
    secret_key: str = "change-me-in-production"
    algorithm: str = "HS256"
    access_token_expire_minutes: int = 60
    refresh_token_expire_days: int = 7
    login_max_failed_attempts: int = 5
    login_lock_minutes: int = 15

    # Database
    database_url: str = "postgresql+psycopg://sigemi:sigemi@localhost:5433/sigemi"
    db_echo: bool = False

    # Broker / cache
    redis_url: str = "redis://localhost:6380/0"
    celery_broker_url: str = "redis://localhost:6380/1"
    celery_result_backend: str = "redis://localhost:6380/2"

    # CORS
    # NoDecode: pydantic-settings would try json.loads on list-typed fields
    # from env/.env sources before validators run, breaking the documented
    # comma-separated format of env.example. The validator below receives
    # the raw string instead.
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"]
    )

    # OTP (RNF-02: TTL maximo de 7 dias corridos)
    otp_ttl_days: int = 7

    # Results delivery (feature 08: PDF + OTP + public portal)
    # `informes_dir` is relative to the backend directory when not absolute.
    informes_dir: str = "storage/informes"

    # Inventory reports (feature 10 S9; G5 decided by the integrator, 2026-12-03):
    # same relative-to-backend convention as informes_dir.
    reportes_dir: str = "storage/reportes"
    portal_url: str = "http://localhost:5173/#/portal"
    portal_sesion_minutos: int = 10
    portal_max_intentos: int = 5
    portal_bloqueo_minutos: int = 15

    # WhatsApp Cloud API
    whatsapp_api_url: str = "https://graph.facebook.com/v20.0"
    whatsapp_phone_number_id: str = ""
    whatsapp_access_token: str = ""
    whatsapp_verify_token: str = ""

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.strip()
            if value.startswith("["):
                # Accept JSON arrays too, for inputs that predate NoDecode.
                try:
                    parsed = json.loads(value)
                except json.JSONDecodeError:
                    parsed = None
                if isinstance(parsed, list):
                    return [str(origin).strip() for origin in parsed]
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @model_validator(mode="after")
    def _reject_dev_defaults_in_production(self) -> Settings:
        """Fail fast when production runs on the development fallbacks.

        The defaults below exist only so a fresh checkout boots against
        ``docker compose``. They are never a valid production configuration.
        """

        if not self.is_production:
            return self

        if self.secret_key == "change-me-in-production":
            raise ValueError("SECRET_KEY must be set in production")
        if "sigemi:sigemi@localhost" in self.database_url:
            raise ValueError("DATABASE_URL must be set in production")
        return self

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() in {"prod", "production"}


@lru_cache
def get_settings() -> Settings:
    """Return the cached settings instance."""

    return Settings()


settings = get_settings()
