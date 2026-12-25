"""TC-INT-01 and TC-SEC-04: accounts, sessions, tokens, lockout and limits, over HTTP with PostgreSQL and Redis."""

import asyncio
import os
import re
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus import main_admin
from nexus.gateway.api import PREFIX, install_api
from nexus.gateway.app import create_app
from nexus.identity.tokens import Claims, Tokens
from nexus.platform.config import Settings
from nexus.platform.errors import RateLimited
from nexus.platform.health import Health
from nexus.platform.housekeeping import housekeeping
from nexus.platform.ratelimit import Limit, RateLimiter, connect

from .conftest import SYSTEM, A, B, url

REDIS = os.environ.get("TEST_REDIS_URL", "")
EMAIL, PASSWORD = "ada@example.test", "correct horse battery"
LOGIN = {"email": EMAIL, "password": PASSWORD}
COOKIE = "nexus_refresh"
Connect = Callable[..., httpx.AsyncClient]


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
    settings = Settings(service="api", database_url="postgresql+asyncpg://u:p@h/d")  # type: ignore[arg-type]
    install_api(app, settings, api_engine, worker_engine, limiter)
    opened: list[httpx.AsyncClient] = []

    def open_browser(address: str = "") -> httpx.AsyncClient:
        transport = httpx.ASGITransport(app, client=(address or f"10.0.0.{len(opened) + 1}", 1))
        opened.append(httpx.AsyncClient(transport=transport, base_url=f"https://test{PREFIX}"))
        return opened[-1]

    yield open_browser
    for client in opened:
        await client.aclose()


@asynccontextmanager
async def as_role(role: str, connection: asyncpg.Connection) -> AsyncIterator[None]:
    await connection.execute(f"SET ROLE {role}")
    yield
    await connection.execute("RESET ROLE")


async def register(client: httpx.AsyncClient, email: str = EMAIL) -> UUID:
    response = await client.post(
        "/auth/register", json={"email": email, "password": PASSWORD, "display_name": "Ada"}
    )
    assert response.status_code == 201, response.text
    return UUID(response.json()["id"])


async def log_in(client: httpx.AsyncClient, **more: Any) -> str:
    """Returns the refresh token and uses the access token from now on."""
    response = await client.post("/auth/login", json=LOGIN | more)
    assert response.status_code == 200, response.text
    client.headers["Authorization"] = f"Bearer {response.json()['access_token']}"
    return client.cookies[COOKIE]


async def refresh(client: httpx.AsyncClient, token: str | None = None, **body: Any) -> httpx.Response:
    if token is not None:
        client.cookies.clear()
        client.cookies.set(COOKIE, token, domain="test.local", path="/api/v1/auth")
    response = await client.post("/auth/refresh", json=body or None)
    if response.status_code == 200:
        client.headers["Authorization"] = f"Bearer {response.json()['access_token']}"
    return response


async def status(client: httpx.AsyncClient) -> int:
    return (await client.get("/me")).status_code


async def audited(owner: asyncpg.Connection) -> list[tuple[str, str]]:
    rows = await owner.fetch(
        "SELECT action, outcome FROM nexus.audit_logs WHERE action LIKE 'auth.%' ORDER BY id"
    )
    return [(r["action"], r["outcome"]) for r in rows]


async def test_register_log_in_refresh_log_out(browser: Connect, owner: asyncpg.Connection) -> None:
    c = browser()
    user = await register(c, "Ada@Example.Test")
    first = await log_in(c, email="ADA@example.test")
    me = (await c.get("/me")).json()
    assert (me["user"]["id"], me["user"]["email"], me["user"]["status"]) == (str(user), EMAIL, "ACTIVE")
    assert (me["organizations"], me["memberships"], me["permissions"]) == ([], [], [])
    before = c.headers["Authorization"]
    renewed = await refresh(c)
    assert renewed.status_code == 200
    assert renewed.headers["Cache-Control"] == "no-store"
    cookie = renewed.headers["set-cookie"].lower()
    assert all(
        x in cookie for x in ("httponly", "secure", "samesite=strict", "path=/api/v1/auth", "max-age=604")
    )
    assert c.cookies[COOKIE] != first
    out = await c.post("/auth/logout")
    assert out.status_code == 204
    assert COOKIE not in c.cookies
    for token in (before, c.headers["Authorization"]):  # both are still within their 10 minutes
        c.headers["Authorization"] = token
        assert await status(c) == 401
    assert (await refresh(c, first)).status_code == 401
    assert await audited(owner) == [(f"auth.{x}", "SUCCESS") for x in ("register", "login", "logout")]


async def test_a_copied_refresh_token_ends_the_session(browser: Connect, owner: asyncpg.Connection) -> None:
    victim, thief = browser(), browser()
    await register(victim)
    stolen = await log_in(victim)
    assert (await refresh(thief, stolen)).status_code == 200
    assert (await refresh(thief)).status_code == 200  # twice, so the copy is not simply the token before
    assert await status(thief) == 200
    assert (await refresh(victim)).status_code == 401
    assert await status(thief) == 401
    assert (await refresh(thief)).status_code == 401
    assert (await audited(owner))[-1] == ("auth.refresh_reused", "DENIED")


async def test_one_refresh_token_works_once_even_at_the_same_moment(browser: Connect) -> None:
    c = browser()
    await register(c)
    token = await log_in(c)
    answers = await asyncio.gather(*(refresh(browser(), token) for _ in range(4)))
    assert sorted(a.status_code for a in answers) == [200, 401, 401, 401]


async def test_a_session_ends_when_it_is_idle_and_after_thirty_days(
    browser: Connect, owner: asyncpg.Connection, worker_engine: AsyncEngine
) -> None:
    c = browser()
    await register(c)
    await log_in(c)
    await owner.execute(
        "UPDATE nexus.sessions SET created_at = now() - interval '29 days' WHERE org_id IS NULL"
    )
    assert "max-age=8" in (await refresh(c)).headers["set-cookie"].lower()  # one day, not seven
    await owner.execute("UPDATE nexus.sessions SET expires_at = now()")
    assert await status(c) == 401
    assert (await refresh(c)).status_code == 401
    await owner.execute("UPDATE nexus.sessions SET expires_at = now() - interval '31 days'")
    await housekeeping(worker_engine)
    assert await owner.fetchval("SELECT count(*) FROM nexus.sessions") == 0


async def test_guessing_locks_the_account_and_every_refusal_looks_the_same(
    browser: Connect, owner: asyncpg.Connection
) -> None:
    c = browser()
    user = await register(c)

    async def attempt(email: str, password: str) -> tuple[int, dict[str, Any]]:
        response = await browser().post("/auth/login", json={"email": email, "password": password})
        body = response.json()
        body.pop("trace_id", None)
        return response.status_code, body

    refusals = [await attempt(EMAIL, f"guess number {n}") for n in range(5)]
    refusals.append(await attempt(EMAIL, PASSWORD))  # right, but locked
    refusals.append(await attempt("nobody@example.test", PASSWORD))
    await owner.execute("UPDATE nexus.users SET locked_until = now() WHERE id = $1", user)
    assert (await attempt(EMAIL, PASSWORD))[0] == 200
    assert await owner.fetchval("SELECT failed_logins FROM nexus.users WHERE id = $1", user) == 0
    await log_in(c)
    await owner.execute("UPDATE nexus.users SET status = 'DISABLED' WHERE id = $1", user)
    assert await status(c) == 401
    assert (await refresh(c)).status_code == 401
    refusals.append(await attempt(EMAIL, PASSWORD))
    assert [r[0] for r in refusals] == [401] * 8
    assert all(r == refusals[0] for r in refusals)
    assert refusals[0][1]["code"] == "INVALID_CREDENTIALS"
    reasons = await owner.fetch(
        "SELECT detail->>'reason' r, source_ip FROM nexus.audit_logs WHERE outcome = 'DENIED'"
    )
    assert [r["r"] for r in reasons] == ["wrong password"] * 5 + ["locked", "disabled"]
    assert str(reasons[0]["source_ip"]).startswith("10.0.0.")


async def test_a_token_is_worth_nothing_without_its_session(
    browser: Connect, owner: asyncpg.Connection
) -> None:
    c, other = browser(), browser()
    user = await register(c)
    await register(other, "bob@example.test")
    await log_in(c)
    await log_in(other, email="bob@example.test")
    session = await owner.fetchval(
        "SELECT id FROM nexus.sessions WHERE user_id <> $1 AND user_agent IS NOT NULL", user
    )
    tokens = Tokens("1" * 64)
    # Correctly signed, but the session does not exist, or belongs to somebody else, or the organization does not fit.
    own = await owner.fetchval("SELECT id FROM nexus.sessions WHERE user_id = $1", user)
    for claims in (Claims(user, uuid4(), None), Claims(user, session, None), Claims(user, own, UUID(A))):
        c.headers["Authorization"] = f"Bearer {tokens.issue(claims)}"
        assert await status(c) == 401
    c.headers["Authorization"] = f"Bearer {tokens.issue(Claims(user, own, None))}"
    assert await status(c) == 200


async def test_a_user_in_two_organizations_chooses_one(browser: Connect, owner: asyncpg.Connection) -> None:
    c = browser()
    user = await register(c)
    for org in (A, B):
        await owner.execute(
            "INSERT INTO nexus.memberships (org_id, user_id, role_id) VALUES ($1, $2, 'VIEWER')", org, user
        )

    async def current() -> tuple[str, int]:
        me = (await c.get("/me")).json()
        assert [o["id"] for o in me["organizations"]] == [A, B]
        return me["org_id"], len(me["memberships"])

    await log_in(c)
    assert await current() == (A, 1)
    await refresh(c, org_id=B)
    assert await current() == (B, 1)
    await refresh(c)
    assert await current() == (B, 1)  # the choice is kept
    foreign = await refresh(c, org_id=str(uuid4()))
    assert (foreign.status_code, foreign.json()["errors"][0]["field"]) == (422, "org_id")
    assert (await c.post("/auth/login", json=LOGIN | {"org_id": str(uuid4())})).status_code == 422
    await owner.execute("DELETE FROM nexus.memberships WHERE org_id = $1 AND user_id = $2", UUID(B), user)
    assert await status(c) == 401  # at once, not after 10 minutes
    assert (await refresh(c)).status_code == 200  # goes on in the remaining organization
    assert (await c.get("/me")).json()["org_id"] == A
    await owner.execute("UPDATE nexus.organizations SET status = 'SUSPENDED' WHERE id = $1", UUID(A))
    assert await status(c) == 401


async def test_the_first_administrator(
    browser: Connect, owner: asyncpg.Connection, database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    address = url(database, "nexus_system", SYSTEM).replace("postgresql:", "postgresql+asyncpg:")
    monkeypatch.setenv("NEXUS_DATABASE_URL", address)
    monkeypatch.setenv("NEXUS_DATABASE_DIRECT_URL", address)
    admin = "root@example.test"

    async def temporary(*, reset: bool = False) -> str:
        found = re.search(r"password: (\S+)", await main_admin.run(admin, reset=reset))
        assert found
        return found[1]

    first = await temporary()
    assert "already" in await main_admin.run(admin, reset=False)
    c, elsewhere = browser(), browser()
    for client in (c, elsewhere):
        await log_in(client, email=admin, password=first)
    me = (await c.get("/me")).json()["user"]
    assert (me["is_super_admin"], me["status"]) == (True, "PENDING")
    refused = await c.get("/me/sessions")
    assert (refused.status_code, refused.json()["code"]) == (403, "PASSWORD_CHANGE_REQUIRED")
    for current, new, field in (
        ("wrong", PASSWORD, "current_password"),
        (first, first, "new_password"),
        (first, "aaaaaaaaaaaaa", "new_password"),
        (first, "short", "new_password"),
    ):
        answer = await c.post("/me/password", json={"current_password": current, "new_password": new})
        assert (answer.status_code, answer.json()["errors"][0]["field"]) == (422, field)
    done = await c.post("/me/password", json={"current_password": first, "new_password": PASSWORD})
    assert done.status_code == 204
    assert (await c.get("/me/sessions")).status_code == 200
    assert await status(elsewhere) == 401  # the change ended the other sessions
    second = await temporary(reset=True)
    assert await status(c) == 401
    assert second != first
    # An account that exists keeps its rights: the command gives a password, not a role.
    assert await owner.fetchval("SELECT count(*) FROM nexus.users WHERE is_super_admin") == 1


async def test_own_sessions(browser: Connect, owner: asyncpg.Connection) -> None:
    c, other = browser(), browser()
    await register(c)
    await register(other, "bob@example.test")
    await log_in(other, email="bob@example.test")
    for _ in range(3):
        await log_in(c)
    pages, cursor = [], ""
    while True:
        page = (await c.get("/me/sessions?limit=2" + (f"&cursor={cursor}" if cursor else ""))).json()
        pages.append([s["current"] for s in page["items"]])
        if "next_cursor" not in page:
            break
        cursor = page["next_cursor"]
    assert pages == [[True, False], [False]]
    last = page["items"][0]["id"]
    assert (await other.delete(f"/me/sessions/{last}")).status_code == 404
    assert (await c.delete(f"/me/sessions/{last}")).status_code == 204
    assert (await c.delete(f"/me/sessions/{last}")).status_code == 404
    assert (await c.delete("/me/sessions/x")).status_code == 404
    assert (await c.get("/me/sessions?limit=0")).status_code == 400
    for wrong in ("x", "%C3%A4", "AAAA"):
        assert (await c.get(f"/me/sessions?cursor={wrong}")).json()["code"] == "INVALID_CURSOR"


async def test_an_address_belongs_to_one_account(browser: Connect, owner: asyncpg.Connection) -> None:
    c = browser()
    await register(c)
    body = {"email": "ADA@example.test", "password": PASSWORD, "display_name": "x"}
    again = await c.post("/auth/register", json=body)
    assert (again.status_code, again.json()["errors"][0]["code"]) == (422, "EMAIL_TAKEN")
    for change in (
        {"email": "x"},
        {"email": "a\x00@example.test"},
        {"password": "short"},
        {"display_name": ""},
        {"display_name": "a\x00"},
        {"is_super_admin": True},
    ):
        response = await browser().post("/auth/register", json=body | {"email": "new@example.test"} | change)
        assert response.status_code == 422, change
        assert PASSWORD not in response.text


async def test_the_database_holds_no_password_and_no_token(
    browser: Connect, owner: asyncpg.Connection
) -> None:
    c = browser()
    await register(c)
    token = await log_in(c)
    everything = ""
    for table in ("users", "sessions", "audit_logs", "outbox_events"):
        rows = await owner.fetch(f"SELECT to_jsonb(t)::text AS row FROM nexus.{table} t")
        everything += "".join(r["row"] for r in rows)
    assert EMAIL in everything
    assert "$argon2id$" in everything
    for secret in (PASSWORD, *token.split("."), c.headers["Authorization"].split(".")[2]):
        assert secret not in everything
        assert secret.encode().hex() not in everything
    async with as_role("nexus_api", owner):
        for column in ("refresh_hash", "family_hash"):
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await owner.execute(f"SELECT {column} FROM nexus.sessions")


async def test_limits(browser: Connect, redis: Redis) -> None:
    # per account, from many addresses
    codes = [(await browser().post("/auth/login", json=LOGIN)).status_code for _ in range(11)]
    assert codes == [401] * 10 + [429]
    # per address, for many accounts
    c = browser("192.0.2.1")
    answers = [await c.post("/auth/login", json=LOGIN | {"email": f"u{n}@example.test"}) for n in range(11)]
    assert [a.status_code for a in answers] == [401] * 10 + [429]
    assert answers[-1].json()["code"] == "RATE_LIMITED"
    assert 1 <= int(answers[-1].headers["Retry-After"]) <= 7
    # per user, reads apart from changes
    c = browser()
    await register(c, "bob@example.test")
    await log_in(c, email="bob@example.test")
    changes = await asyncio.gather(*(c.delete(f"/me/sessions/{uuid4()}") for _ in range(125)))
    assert 1 <= [r.status_code for r in changes].count(429) <= 5
    assert await status(c) == 200
    assert not any(EMAIL.encode() in key for key in await redis.keys())


async def test_the_limit_is_exact_and_shared_by_all_processes(redis: Redis) -> None:
    one, two = RateLimiter(redis), RateLimiter(connect(REDIS))
    limit = Limit("exact", 20)

    async def allowed(limiter: RateLimiter) -> bool:
        try:
            await limiter.check(limit, "x")
        except RateLimited:
            return False
        return True

    results = await asyncio.gather(*(allowed(x) for x in (one, two) for _ in range(20)))
    assert results.count(True) == 20
    assert 0 < await redis.pttl((await redis.keys("nexus:rate:exact:*"))[0]) <= 60_000
    await two.close()
