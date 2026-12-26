"""Typed runtime configuration with fail-closed NAS validation."""

from __future__ import annotations

import stat
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from billzebub.jev import DEFAULT_MIN_CONFIDENCE, DEFAULT_MODEL, DEFAULT_TIMEOUT_SECONDS


class Environment(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    NAS = "nas"


class Settings(BaseSettings):
    """Configuration shared by the API, worker, migrations, and CLI."""

    model_config = SettingsConfigDict(
        env_prefix="BILLZEBUB_",
        extra="forbid",
        frozen=True,
    )

    environment: Environment = Environment.DEVELOPMENT
    database_url: SecretStr = SecretStr(
        "postgresql+psycopg://billzebub:billzebub-development-only@127.0.0.1:54329/billzebub_test"
    )
    database_url_file: Path | None = None
    artifact_root: Path = Path(".tmp/artifacts")
    artifact_max_bytes: int = Field(default=100 * 1024 * 1024, gt=0)
    statement_inbox_root: Path = Path(".tmp/statement-inbox")
    statement_password_root: Path = Path(".tmp/statement-passwords")
    statement_stable_seconds: float = Field(default=30.0, gt=0, le=3600)
    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8000, ge=1, le=65535)
    trust_tailscale_headers: bool = False
    tailscale_header_auth_enabled: bool = True
    tailscale_allowed_logins: tuple[str, ...] = ()
    # Stopgap until per-user financial scoping: the only platform identity allowed
    # on bill data routes. Unset means every platform session/device token is denied.
    platform_owner_email: str | None = None
    development_identity: str | None = None
    identity_service_url: str | None = None
    identity_jwks_url: str | None = None
    identity_issuer: str = "https://apps.wuchuan.xyz"
    identity_client_secret: SecretStr | None = None
    identity_client_secret_file: Path | None = None
    public_origin: str | None = None
    turnstile_site_key: str | None = None
    apps_shell_url: str = "https://apps.wuchuan.xyz"
    auth_rate_limit_per_10min: int = Field(default=30, ge=1)
    upload_rate_limit_per_10min: int = Field(default=60, ge=1)
    api_token_rate_limit_per_minute: int = Field(default=120, ge=1)
    api_token_session_minutes: int = Field(default=30, ge=1, le=30)
    worker_poll_seconds: float = Field(default=1.0, gt=0, le=60)
    apple_wallet_timezone: str | None = None
    apple_wallet_max_bytes: int = Field(default=16 * 1024, gt=0, le=1024 * 1024)
    web_root: Path | None = None
    vapid_public_key: str | None = None
    vapid_private_key_file: Path | None = None
    vapid_contact: str = "mailto:owner@localhost"
    reminder_hour: int = Field(default=9, ge=0, le=23)
    jev_model: str = DEFAULT_MODEL
    jev_min_confidence: Decimal = DEFAULT_MIN_CONFIDENCE
    jev_timeout_seconds: float = Field(default=DEFAULT_TIMEOUT_SECONDS, gt=0, le=120)
    jev_catchup_hour: int = Field(default=21, ge=0, le=23)
    jev_catchup_timezone: str = "Asia/Singapore"

    @field_validator("artifact_root", "statement_inbox_root", "statement_password_root")
    @classmethod
    def resolve_runtime_path(cls, value: Path) -> Path:
        return value.expanduser().resolve()

    @field_validator(
        "database_url_file", "web_root", "vapid_private_key_file", "identity_client_secret_file"
    )
    @classmethod
    def resolve_optional_runtime_path(cls, value: Path | None) -> Path | None:
        return value.expanduser().absolute() if value is not None else None

    @field_validator("tailscale_allowed_logins")
    @classmethod
    def normalize_logins(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(dict.fromkeys(login.strip().casefold() for login in value if login.strip()))

    @field_validator("public_origin")
    @classmethod
    def normalize_public_origin(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip().rstrip("/").lower()
        return normalized or None

    @field_validator("platform_owner_email")
    @classmethod
    def normalize_platform_owner_email(cls, value: str | None) -> str | None:
        normalized = (value or "").strip().casefold()
        return normalized or None

    @field_validator("apple_wallet_timezone")
    @classmethod
    def validate_apple_wallet_timezone(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as error:
            raise ValueError("Apple Wallet timezone must be an IANA timezone") from error
        return value

    @field_validator("jev_model")
    @classmethod
    def normalize_jev_model(cls, value: str) -> str:
        return value.strip() or DEFAULT_MODEL

    @field_validator("jev_min_confidence")
    @classmethod
    def validate_jev_min_confidence(cls, value: Decimal) -> Decimal:
        if not Decimal("0") <= value <= Decimal("1"):
            raise ValueError("Jev minimum confidence must be between 0 and 1")
        return value

    @field_validator("jev_catchup_timezone")
    @classmethod
    def validate_jev_catchup_timezone(cls, value: str) -> str:
        timezone = value.strip() or "Asia/Singapore"
        try:
            ZoneInfo(timezone)
        except ZoneInfoNotFoundError as error:
            raise ValueError("Jev catch-up timezone must be an IANA timezone") from error
        return timezone

    @model_validator(mode="after")
    def validate_security_mode(self) -> Self:
        if self.environment is not Environment.NAS:
            return self
        has_tailscale = (
            self.trust_tailscale_headers
            and self.tailscale_header_auth_enabled
            and bool(self.tailscale_allowed_logins)
        )
        has_platform = self.identity_service_url is not None and (
            self.identity_client_secret is not None or self.identity_client_secret_file is not None
        )
        if not has_tailscale and not has_platform:
            if not self.trust_tailscale_headers:
                raise ValueError("NAS mode requires trusted Tailscale headers")
            raise ValueError("NAS mode requires at least one allowlisted Tailscale login")
        if has_platform and not (self.public_origin or "").strip():
            raise ValueError("NAS mode with platform auth requires public_origin")
        if self.development_identity is not None:
            raise ValueError("NAS mode forbids a development identity")
        if self.database_url_file is None:
            raise ValueError("NAS mode requires a private database URL file")
        self._read_database_url_file()
        return self

    @property
    def database_url_value(self) -> str:
        """Reveal the URL only at the database construction seam."""
        if self.database_url_file is not None:
            return self._read_database_url_file()
        return self.database_url.get_secret_value()

    def _read_database_url_file(self) -> str:
        if self.database_url_file is None:
            raise ValueError("database URL file is not configured")
        try:
            metadata = self.database_url_file.lstat()
        except OSError as error:
            raise ValueError("database URL file is unavailable") from error
        if (
            not stat.S_ISREG(metadata.st_mode)
            or self.database_url_file.is_symlink()
            or metadata.st_mode & 0o077
        ):
            raise ValueError("database URL file is not private")
        try:
            value = self.database_url_file.read_text(encoding="utf-8").strip()
        except OSError as error:
            raise ValueError("database URL file is unavailable") from error
        if not value or len(value) > 4096:
            raise ValueError("database URL file is invalid")
        return value

    @property
    def resolved_identity_jwks_url(self) -> str | None:
        if self.identity_jwks_url:
            return self.identity_jwks_url
        if self.identity_service_url:
            return self.identity_service_url.rstrip("/") + "/.well-known/jwks.json"
        return None

    @property
    def identity_client_secret_value(self) -> str | None:
        if self.identity_client_secret_file is not None:
            return self._read_private_file(
                self.identity_client_secret_file, label="identity client secret"
            )
        if self.identity_client_secret is not None:
            return self.identity_client_secret.get_secret_value()
        return None

    @staticmethod
    def _read_private_file(path: Path, *, label: str) -> str:
        try:
            metadata = path.lstat()
        except OSError as error:
            raise ValueError(f"{label} file is unavailable") from error
        if not stat.S_ISREG(metadata.st_mode) or path.is_symlink() or metadata.st_mode & 0o077:
            raise ValueError(f"{label} file is not private")
        try:
            value = path.read_text(encoding="utf-8").strip()
        except OSError as error:
            raise ValueError(f"{label} file is unavailable") from error
        if not value or len(value) > 4096:
            raise ValueError(f"{label} file is invalid")
        return value
