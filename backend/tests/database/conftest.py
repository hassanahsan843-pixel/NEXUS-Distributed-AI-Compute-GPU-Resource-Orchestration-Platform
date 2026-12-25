"""Tests against a real PostgreSQL. `task test:database` starts one and sets TEST_DATABASE_URL to its owner."""

import asyncio
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from urllib.parse import urlsplit

import asyncpg
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.platform.config import Service, Settings
from nexus.platform.database import create_engine
from nexus.platform.migrate import migrate

ADMIN = os.environ.get("TEST_DATABASE_URL", "")  # postgresql://owner:password@host:port/postgres
API, SYSTEM = "api-role-password", "system-role-password"
A, B = "00000000-0000-0000-0000-00000000000a", "00000000-0000-0000-0000-00000000000b"
FIXTURES = (Path(__file__).parent / "two_tenants.sql").read_text(encoding="utf-8")
NewDatabase = Callable[[str], Awaitable[str]]


def url(database: str, user: str = "", password: str = "") -> str:
    parts = urlsplit(ADMIN)
    login = f"{user}:{password}" if user else f"{parts.username}:{parts.password}"
    return f"postgresql://{login}@{parts.hostname}:{parts.port}/{database}"


def settings(database: str, environment: str = "test") -> Settings:
    values = {
        "database_owner_url": url(database).replace("postgresql:", "postgresql+asyncpg:"),
        "database_api_password": API,
        "database_system_password": SYSTEM,
    }
    return Settings(service="migrate", environment=environment, **values)  # type: ignore[arg-type]


def engine_of(database: str, service: Service) -> AsyncEngine:
    """The same engine, role and limits as the process has."""
    login = ("nexus_api", API) if service == "api" else ("nexus_system", SYSTEM)
    address = url(database, *login).replace("postgresql:", "postgresql+asyncpg:")
    return create_engine(Settings(service=service, database_url=address, database_direct_url=address))  # type: ignore[arg-type]


@pytest.fixture
async def new_database() -> AsyncIterator[NewDatabase]:
    if not ADMIN:
        pytest.fail("TEST_DATABASE_URL is not set. Run these tests with `task test:database`")
    for attempt in range(60):  # the server may still be starting
        try:
            admin = await asyncpg.connect(ADMIN)
            break
        except (OSError, asyncpg.PostgresError):
            if attempt == 59:
                raise
            await asyncio.sleep(0.5)
    created = []

    async def create(name: str) -> str:
        await admin.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
        await admin.execute(f"CREATE DATABASE {name}")
        created.append(name)
        return name

    yield create
    for name in created:
        await admin.execute(f"DROP DATABASE {name} WITH (FORCE)")
    await admin.close()


@pytest.fixture
async def database(new_database: NewDatabase) -> str:
    """An empty database at the newest version."""
    name = await new_database("migrated")
    await migrate(settings(name))
    return name


@pytest.fixture
async def owner(database: str) -> AsyncIterator[asyncpg.Connection]:
    connection = await asyncpg.connect(url(database))
    yield connection
    await connection.close()


@pytest.fixture
async def api(database: str, owner: asyncpg.Connection) -> AsyncIterator[asyncpg.Connection]:
    """The role of the API, with rows of two organizations in every table."""
    await owner.execute(FIXTURES)
    connection = await asyncpg.connect(url(database, "nexus_api", API))
    yield connection
    await connection.close()


@pytest.fixture
async def api_engine(database: str, owner: asyncpg.Connection) -> AsyncIterator[AsyncEngine]:
    await owner.execute(FIXTURES)
    await owner.execute("DELETE FROM nexus.outbox_events; DELETE FROM nexus.idempotency_keys")
    engine = engine_of(database, "api")
    yield engine
    await engine.dispose()


@pytest.fixture
async def worker_engine(database: str) -> AsyncIterator[AsyncEngine]:
    engine = engine_of(database, "worker")
    yield engine
    await engine.dispose()
