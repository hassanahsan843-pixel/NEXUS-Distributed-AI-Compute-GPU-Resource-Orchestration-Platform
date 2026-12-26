"""Settings from NEXUS_* environment variables. A process that is configured wrongly does not start."""

import re
import sys
from ipaddress import ip_network
from pathlib import Path
from typing import Literal
from urllib.parse import unquote, urlsplit

from pydantic import Field, SecretStr, ValidationError, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Service = Literal["api", "scheduler", "worker", "migrate"]
# Every process gets only the database role it needs: API role, system role, owner of the tables.
DATABASE: dict[str, str] = {
    "api": "database_url",
    "scheduler": "database_direct_url",
    "worker": "database_direct_url",
    "migrate": "database_owner_url",
}
# What a process cannot work without. The api uses the system role only where no tenant is known (LLD).
REQUIRED: dict[str, tuple[str, ...]] = {
    "api": (
        "database_url",
        "database_direct_url",
        "redis_url",
        "jwt_private_key",
        "agent_ca_file",
        "agent_ca_key_file",
    ),
    "scheduler": ("database_direct_url",),
    "worker": ("database_direct_url", "redis_url"),
    "migrate": ("database_owner_url",),
}
WEAK_PASSWORDS = {"", "nexus", "postgres", "password", "changeme", "change-me", "secret", "admin"}


class Settings(BaseSettings):
    # Input values are hidden in errors, because they can be secrets.
    model_config = SettingsConfigDict(env_prefix="NEXUS_", hide_input_in_errors=True, frozen=True)

    service: Service
    environment: Literal["local", "test", "staging", "production"] = "local"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    trusted_proxies: str = ""  # addresses or networks whose X-Forwarded-For counts, with commas
    database_url: SecretStr | None = None
    database_direct_url: SecretStr | None = None
    database_owner_url: SecretStr | None = None
    database_api_password: SecretStr | None = None  # migrate gives these to the two roles
    database_system_password: SecretStr | None = None
    redis_url: SecretStr | None = None
    jwt_private_key: SecretStr | None = None  # Ed25519: 32 random bytes as hex digits
    jwt_previous_key: SecretStr | None = None  # still accepted while the key is being changed
    agent_ca_file: Path | None = None  # certificates of the private CA; the first one issues
    agent_ca_key_file: Path | None = None
    agent_server_names: str = "localhost,127.0.0.1"  # by which agents reach this server
    agent_port: int = Field(default=8002, ge=1, le=65535)  # mutual TLS
    agent_bootstrap_port: int = Field(default=8003, ge=1, le=65535)
    database_pool_size: int = Field(default=5, ge=4, le=20)  # the worker holds up to 4 at once
    # Heartbeats come every 5 s.
    node_suspect_seconds: int = Field(default=15, ge=10, le=600)
    node_lost_seconds: int = Field(default=45, ge=20, le=3600)
    readiness_timeout_seconds: float = Field(default=2, gt=0, le=10)
    loop_stale_seconds: float = Field(default=60, ge=1, le=600)
    shutdown_grace_seconds: int = Field(default=10, ge=0, le=60)

    @property
    def database(self) -> SecretStr:
        url: SecretStr | None = getattr(self, DATABASE[self.service])
        assert url is not None  # noqa: S101  guaranteed by the validator
        return url

    @property
    def statement_timeout_ms(self) -> int:
        return 5_000 if self.service == "api" else 15_000

    @model_validator(mode="after")
    def _check(self) -> "Settings":
        if self.node_lost_seconds <= self.node_suspect_seconds:
            raise ValueError("NEXUS_NODE_LOST_SECONDS must be more than NEXUS_NODE_SUSPECT_SECONDS")
        for field in REQUIRED[self.service]:
            if getattr(self, field) is None:
                raise ValueError(f"NEXUS_{field.upper()} is required for the {self.service} process")
        for field in REQUIRED[self.service]:
            if field.startswith("database_"):
                self._check_database(f"NEXUS_{field.upper()}", getattr(self, field))
        for proxy in filter(None, self.trusted_proxies.split(",")):
            try:
                ip_network(proxy.strip())
            except ValueError:
                raise ValueError("NEXUS_TRUSTED_PROXIES must look like 10.0.0.5,10.1.0.0/16") from None
        if self.redis_url and not re.match(r"rediss?://[^/]", self.redis_url.get_secret_value()):
            raise ValueError("NEXUS_REDIS_URL must look like redis://:password@host:6379/0")
        for field in ("jwt_private_key", "jwt_previous_key"):
            key: SecretStr | None = getattr(self, field)
            if key is not None and not re.fullmatch("[0-9a-f]{64}", key.get_secret_value()):
                raise ValueError(f"NEXUS_{field.upper()} must be 64 hex digits (openssl rand -hex 32)")
        for field in ("database_api_password", "database_system_password"):
            password: SecretStr | None = getattr(self, field)
            if password is not None and password.get_secret_value().lower() in WEAK_PASSWORDS:
                raise ValueError(f"NEXUS_{field.upper()} is empty or a default password")
        return self

    def _check_database(self, name: str, secret: SecretStr) -> None:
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
