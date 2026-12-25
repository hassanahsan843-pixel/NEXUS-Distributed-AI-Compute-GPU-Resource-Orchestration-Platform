"""Brings the database to a schema version and sets the passwords of the two roles."""

import base64
import hashlib
import hmac
import logging
import secrets
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, NullPool, text
from sqlalchemy.ext.asyncio import create_async_engine

from nexus.platform.config import Settings

log = logging.getLogger(__name__)
LOCK = 0x4E455855  # any fixed number: only one migration runs at a time


def scram_verifier(password: str) -> str:
    """What PostgreSQL stores for a password. Sent instead of it, so the password reaches no server log."""
    salt, rounds = secrets.token_bytes(16), 4096
    salted = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, rounds)
    stored = hashlib.sha256(hmac.digest(salted, b"Client Key", "sha256")).digest()
    server = hmac.digest(salted, b"Server Key", "sha256")
    salt64, stored64, server64 = (base64.b64encode(x).decode() for x in (salt, stored, server))
    return f"SCRAM-SHA-256${rounds}:{salt64}${stored64}:{server64}"


def _config(connection: Connection) -> Config:
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).parent / "migrations").replace("%", "%%"))
    config.attributes["connection"] = connection
    return config


def _run(connection: Connection, settings: Settings, target: str) -> None:
    connection.execute(text("SELECT pg_advisory_xact_lock(:n)"), {"n": LOCK})
    # A migration that waits for a lock blocks everybody behind it, so it gives up early.
    connection.execute(text("SET LOCAL lock_timeout = '5s'"))
    config = _config(connection)
    if target == "head":
        command.upgrade(config, target)
    else:
        command.downgrade(config, target)
    for role, password in (
        ("nexus_api", settings.database_api_password),
        ("nexus_system", settings.database_system_password),
    ):
        if password is not None and target == "head":
            verifier = scram_verifier(password.get_secret_value())
            connection.exec_driver_sql(f"ALTER ROLE {role} PASSWORD '{verifier}'")


async def migrate(settings: Settings, target: str = "head") -> str | None:
    """Everything happens in one transaction: a failed migration leaves the database as it was."""
    if target != "head" and settings.environment not in ("local", "test"):
        raise ValueError("going back deletes data and is allowed only in 'local' and 'test'")
    engine = create_async_engine(
        settings.database.get_secret_value(),
        poolclass=NullPool,
        hide_parameters=True,
        connect_args={"timeout": 5},
    )
    try:
        async with engine.begin() as connection:
            await connection.run_sync(_run, settings, target)
            query = text("SELECT version_num FROM public.alembic_version")
            version: str | None = (await connection.execute(query)).scalar()
    finally:
        await engine.dispose()
    log.info("database migrated", extra={"schema_version": version})
    return version
