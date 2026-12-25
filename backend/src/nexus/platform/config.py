"""Settings from NEXUS_* environment variables. A process that is configured wrongly does not start."""

import os
import sys
from typing import Literal
from urllib.parse import unquote, urlsplit

from pydantic import Field, SecretStr, ValidationError, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Service = Literal["api", "scheduler", "worker"]
WEAK_PASSWORDS = {"", "nexus", "postgres", "password", "changeme", "change-me", "secret", "admin"}


class Settings(BaseSettings):
    # Input values are hidden in errors, because they can be secrets.
    model_config = SettingsConfigDict(env_prefix="NEXUS_", hide_input_in_errors=True, frozen=True)

    service: Service
    environment: Literal["local", "test", "staging", "production"] = "local"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    database_url: SecretStr | None = None
    database_direct_url: SecretStr | None = None
    database_pool_size: int = Field(default=5, ge=1, le=20)
    readiness_timeout_seconds: float = Field(default=2, gt=0, le=10)
    loop_stale_seconds: float = Field(default=60, ge=1, le=600)
    shutdown_grace_seconds: int = Field(default=10, ge=0, le=60)

    @property
    def database(self) -> SecretStr:
        """The API uses the role limited by row-level security; the other processes use the system role."""
        url = self.database_url if self.service == "api" else self.database_direct_url
        assert url is not None  # noqa: S101  guaranteed by the validator
        return url

    @property
    def statement_timeout_ms(self) -> int:
        return 5_000 if self.service == "api" else 15_000

    @model_validator(mode="after")
    def _check_database(self) -> "Settings":
        name = "NEXUS_DATABASE_URL" if self.service == "api" else "NEXUS_DATABASE_DIRECT_URL"
        secret = self.database_url if self.service == "api" else self.database_direct_url
        if secret is None:
            raise ValueError(f"{name} is required for the {self.service} process")
        try:
            url = urlsplit(secret.get_secret_value())
            usable = url.scheme == "postgresql+asyncpg" and bool(url.hostname) and bool(url.path.strip("/"))
            _ = url.port
        except ValueError:
            usable = False
        if not usable:
            raise ValueError(f"{name} must look like postgresql+asyncpg://user:password@host:5432/database")
        if self.environment != "local" and unquote(url.password or "").lower() in WEAK_PASSWORDS:
            raise ValueError(f"{name} has no password or a default one; only 'local' allows that")
        return self


def load_settings(service: Service) -> Settings:
    try:
        return Settings(service=service)
    except ValidationError as error:
        for problem in error.errors(include_input=False, include_context=False, include_url=False):
            name = "NEXUS_" + str(problem["loc"][0]).upper() + ": " if problem["loc"] else ""
            print(
                f"configuration error: {name}{problem['msg'].removeprefix('Value error, ')}", file=sys.stderr
            )
        raise SystemExit(2) from None
