"""Tests against a real PostgreSQL. `task test:database` starts one and sets TEST_DATABASE_URL to its owner."""

import asyncio
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.gateway.api import PREFIX, install_api
from nexus.gateway.app import create_app
from nexus.identity.tokens import Claims, Tokens
from nexus.platform.config import Service, Settings
from nexus.platform.database import create_engine
from nexus.platform.health import Health
from nexus.platform.migrate import migrate
from nexus.platform.ratelimit import RateLimiter, connect

from .agent_client import agent, authority, server, token  # noqa: F401  fixtures

ADMIN = os.environ.get("TEST_DATABASE_URL", "")  # postgresql://owner:password@host:port/postgres
API, SYSTEM = "api-role-password", "system-role-password"
A, B = "00000000-0000-0000-0000-00000000000a", "00000000-0000-0000-0000-00000000000b"
FIXTURES = (Path(__file__).parent / "two_tenants.sql").read_text(encoding="utf-8")
NewDatabase = Callable[[str], Awaitable[str]]
REDIS = os.environ.get("TEST_REDIS_URL", "")
Connect = Callable[..., httpx.AsyncClient]
Person = Callable[..., Awaitable[httpx.AsyncClient]]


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


@pytest.fixture
async def redis() -> AsyncIterator[Redis]:
    assert REDIS, "TEST_REDIS_URL is not set. Run these tests with `task test:database`"
    client = connect(REDIS)
    for _ in range(40):  # the server may still be starting
        try:
            await client.flushall()
            break
        except Exception:
            await asyncio.sleep(0.25)
    yield client
    await client.aclose()


@pytest.fixture
async def browser(
    api_engine: AsyncEngine, worker_engine: AsyncEngine, redis: Redis
) -> AsyncIterator[Connect]:
    """Each call is another browser, with its own cookies and address."""
    app = create_app(health=Health(ready={}, alive={}, timeout=1), engine=api_engine)
    limiter = RateLimiter(redis)
    settings = Settings(service="api", database_url="postgresql+asyncpg://u:p@h/d", redis_url=REDIS)  # type: ignore[arg-type]
    live = install_api(app, settings, api_engine, worker_engine, limiter)
    opened: list[httpx.AsyncClient] = []

    def open_browser(address: str = "") -> httpx.AsyncClient:
        transport = httpx.ASGITransport(app, client=(address or f"10.0.0.{len(opened) + 1}", 1))
        opened.append(httpx.AsyncClient(transport=transport, base_url=f"https://test{PREFIX}"))
        return opened[-1]

    yield open_browser
    for client in opened:
        await client.aclose()
    await live.stop()


@pytest.fixture
def person(browser: Connect, owner: asyncpg.Connection) -> Person:
    """Somebody who is logged in: with a role in an organization, with none, or as a Super Admin."""

    async def create(
        email: str, role: str | None = None, org: str = A, team: UUID | None = None, admin: bool = False
    ) -> httpx.AsyncClient:
        user = await owner.fetchval(
            "INSERT INTO nexus.users (email, display_name, is_super_admin) VALUES ($1, 'x', $2) RETURNING id",
            email,
            admin,
        )
        if role:
            await owner.execute(
                "INSERT INTO nexus.memberships (org_id, user_id, team_id, role_id) VALUES ($1, $2, $3, $4)",
                org,
                user,
                team,
                role,
            )
        session = await owner.fetchval(
            "INSERT INTO nexus.sessions (user_id, refresh_hash, family_hash, expires_at)"
            " VALUES ($1, uuid_send($2), uuid_send($2), now() + interval '1 hour') RETURNING id", user, uuid4()
        )  # fmt: skip
        client = browser()
        access = Tokens("1" * 64).issue(Claims(user, session, UUID(org) if role else None))
        client.headers["Authorization"] = f"Bearer {access}"
        return client

    return create


@pytest.fixture
async def team(api_engine: AsyncEngine, owner: asyncpg.Connection) -> UUID:
    """The team of organization A."""
    found: UUID = await owner.fetchval("SELECT id FROM nexus.teams WHERE org_id = $1", UUID(A))
    return found
