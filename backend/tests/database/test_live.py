"""TC-INT-08 and TC-SEC-21: live updates, over a real server and Redis."""

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import suppress
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
import uvicorn
import websockets
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine
from websockets.asyncio.client import ClientConnection

from nexus.gateway import live as module
from nexus.gateway.api import PREFIX, install_api
from nexus.gateway.app import create_app
from nexus.gateway.live import Live
from nexus.main_worker import CONSUMERS
from nexus.platform.config import Settings
from nexus.platform.health import Health
from nexus.platform.live import CHANNEL, Announcer, Hint
from nexus.platform.logging import configure_logging
from nexus.platform.ratelimit import RateLimiter, connect
from nexus.platform.relay import Relay

from .conftest import REDIS, A, B, Person
from .test_jobs import cluster as cluster
from .test_jobs import submit

Open = Callable[..., Awaitable["Listener"]]


class Listener:
    def __init__(self, socket: ClientConnection) -> None:
        self.socket = socket

    async def next(self, seconds: float = 3) -> dict[str, Any]:
        return dict(json.loads(await asyncio.wait_for(self.socket.recv(), seconds)))

    async def ask(self, *topics: str, op: str = "subscribe") -> None:
        await self.socket.send(json.dumps({"op": op, "topics": topics}))

    async def nothing(self, seconds: float = 0.3) -> None:
        with pytest.raises(TimeoutError):
            raise AssertionError(await self.next(seconds))

    async def end(self, seconds: float = 3) -> int:
        with suppress(websockets.ConnectionClosed):
            async with asyncio.timeout(seconds):
                async for _ in self.socket:  # it stops reading after some messages, and then hears of no end
                    pass
        assert self.socket.close_code is not None
        return self.socket.close_code


@pytest.fixture
async def live(
    api_engine: AsyncEngine, worker_engine: AsyncEngine, redis: Redis
) -> AsyncIterator[tuple[Live, int]]:
    app = create_app(health=Health(ready={}, alive={}, timeout=1), engine=api_engine)
    settings = Settings(service="api", database_url="postgresql+asyncpg://u:p@h/d", redis_url=REDIS)  # type: ignore[arg-type]
    started = install_api(app, settings, api_engine, worker_engine, RateLimiter(redis))
    server = uvicorn.Server(
        uvicorn.Config(app, port=0, log_config=None, ws="websockets-sansio", ws_max_size=16_384)
    )
    started.start()
    task = asyncio.create_task(server.serve())
    async with asyncio.timeout(5):
        while not (server.started and started.hub.hears):
            await asyncio.sleep(0.01)
    yield started, server.servers[0].sockets[0].getsockname()[1]
    server.should_exit = True
    await task
    await started.stop()


async def ticket_of(client: httpx.AsyncClient) -> str:
    answer = await client.post("/ws-tickets")
    assert answer.status_code == 201, answer.text
    return str(answer.json()["ticket"])


@pytest.fixture
async def listen(live: tuple[Live, int]) -> AsyncIterator[Open]:
    opened: list[ClientConnection] = []

    async def open_connection(client: httpx.AsyncClient, *topics: str, ticket: str = "") -> Listener:
        address = f"ws://127.0.0.1:{live[1]}{PREFIX}/ws?ticket={ticket or await ticket_of(client)}"
        opened.append(await websockets.connect(address))
        listener = Listener(opened[-1])
        if topics:
            await listener.ask(*topics)
            assert await listener.next() == {"type": "subscribed", "topics": list(topics)}
        return listener

    yield open_connection
    for socket in opened:
        await socket.close()


@pytest.fixture
async def relay(worker_engine: AsyncEngine, redis: Redis) -> AsyncIterator[Relay]:
    announcer = Announcer(connect(REDIS))
    yield Relay(worker_engine, CONSUMERS, announcer)
    await announcer.close()


def hint(**changes: Any) -> Hint:
    one = uuid4()
    values: dict[str, Any] = {
        "entity": "job",
        "id": one,
        "version": 1,
        "key": one,
        "org": UUID(A),
        "team": None,
    }
    return Hint(**(values | changes))


async def refused(listen: Open, client: httpx.AsyncClient, ticket: str) -> bool:
    with pytest.raises(websockets.InvalidStatus) as error:
        await listen(client, ticket=ticket)
    return error.value.response.status_code == 403


async def test_a_change_reaches_the_client_and_a_reconnect_misses_nothing(
    cluster: None, relay: Relay, person: Person, listen: Open, team: UUID
) -> None:
    """TC-INT-08: subscribe, change, disconnect, change, reconnect."""
    ada = await person("ada@example.test", "ML_ENGINEER", team=team)
    listener = await listen(ada, "jobs", "cluster")
    job = (await submit(ada)).json()["id"]
    await listener.nothing(0.1)  # the relay has not run
    await relay.round()
    message = await listener.next()
    assert message.items() >= {"topic": "jobs", "type": "changed", "entity": "job", "id": job}.items()
    while message["version"] < 3:  # SUBMITTED, VALIDATING, QUEUED; several may come as one
        message = await listener.next()
    assert (await ada.get(f"/jobs/{job}")).json()["state"] == "QUEUED"

    await listener.socket.close()
    second = (await submit(ada)).json()["id"]
    await relay.round()
    listener = await listen(ada, "jobs", f"job:{second}")
    # Everything from before the answer to the subscription is in the API,
    shown = {x["id"]: x["state"] for x in (await ada.get("/jobs")).json()["items"]}
    assert shown == {job: "QUEUED", second: "QUEUED"}
    third = (await submit(ada)).json()["id"]
    await relay.round()
    assert (await listener.next())["id"] == third  # and everything after it arrives.


async def test_a_ticket_works_once_and_for_half_a_minute(
    live: tuple[Live, int], person: Person, listen: Open, redis: Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    ada = await person("ada@example.test", "VIEWER")
    ticket = await ticket_of(ada)
    [key] = await redis.keys("nexus:ticket:*")
    assert ticket not in f"{key!r} {await redis.get(key)!r}"
    assert 28_000 < await redis.pttl(key) <= 30_000
    await listen(ada, ticket=ticket)
    assert await refused(listen, ada, ticket)
    assert await refused(listen, ada, "unknown")
    old = await ticket_of(ada)
    await redis.pexpire((await redis.keys("nexus:ticket:*"))[0], 1)
    await asyncio.sleep(0.02)
    assert await refused(listen, ada, old)


async def test_no_ticket_without_a_login(person: Person, live: tuple[Live, int], browser: Any) -> None:
    assert (await browser().post("/ws-tickets")).status_code == 401
    ada = await person("ada@example.test", "ORG_ADMIN")
    made = await ada.post("/api-keys", json={"name": "script", "scopes": ["job:read"]})
    script = browser()
    script.headers["X-API-Key"] = made.json()["secret"]
    assert (await script.post("/ws-tickets")).json()["code"] == "NOT_PERMITTED"


async def test_foreign_topics_are_refused_and_foreign_changes_stay_unknown(
    cluster: None, live: tuple[Live, int], person: Person, listen: Open, team: UUID, owner: asyncpg.Connection
) -> None:
    ada = await person("ada@example.test", "ML_ENGINEER", team=team)
    other_team = await owner.fetchval(
        "INSERT INTO nexus.teams (org_id, name) VALUES ($1, 'other') RETURNING id", UUID(A)
    )
    zoe = await person("zoe@example.test", "ML_ENGINEER", team=other_team)
    foreign_node = await owner.fetchval("SELECT id FROM nexus.nodes WHERE hostname = 'node-b'")
    own_node = await owner.fetchval("SELECT id FROM nexus.nodes WHERE hostname = 'node-a'")
    job = (await submit(ada)).json()["id"]

    listener = await listen(zoe, "jobs", "cluster")
    wrong = [f"node:{foreign_node}", f"job:{uuid4()}", f"job:{job}", "all", "incidents", "job:x"]
    await listener.ask(*wrong, f"node:{own_node}")
    codes = {}
    for _ in wrong:
        answer = await listener.next()
        assert answer["type"] == "refused"
        codes[answer["topic"]] = answer["code"]
    assert codes == dict.fromkeys(wrong, "NOT_FOUND") | {f"job:{job}": "NOT_PERMITTED"}
    assert await listener.next() == {"type": "subscribed", "topics": [f"node:{own_node}"]}

    hub = live[0].hub
    own = hint(team=other_team)

    def tell(*hints: Hint) -> None:
        for connection in hub._connections:
            for one in hints:
                connection.offer(one)

    tell(hint(org=UUID(B), team=other_team), hint(org=None), hint(team=team), hint(team=None), own)
    assert (await listener.next())["id"] == str(own.id)
    gpu = hint(entity="gpu", key=own_node, org=None, version=4)
    tell(hint(entity="node", key=foreign_node, id=foreign_node, org=None), gpu)
    seen = [await listener.next() for _ in range(3)]
    assert {"topic": "cluster", "type": "changed", "entity": "node"} in seen  # not which one
    assert {"topic": "cluster", "type": "changed", "entity": "gpu"} in seen
    assert {
        "topic": f"node:{own_node}", "type": "changed", "entity": "gpu", "id": str(gpu.id), "version": 4,
    } in seen  # fmt: skip
    await listener.ask("jobs", op="unsubscribe")
    await listener.ask("cluster")
    await listener.next()
    tell(own)
    await listener.nothing()


async def test_a_super_admin_needs_an_organization(
    person: Person, listen: Open, owner: asyncpg.Connection
) -> None:
    root = await person("root@example.test", admin=True)
    listener = await listen(root)
    await listener.ask("jobs")
    assert (await listener.next())["code"] == "ORGANIZATION_REQUIRED"
    root.headers["X-Org-Id"] = B
    await listen(root, "jobs", "cluster")
    requests = "SELECT detail->>'request' FROM nexus.audit_logs WHERE action = 'org.access' AND org_id = $1"
    assert await owner.fetchval(requests, UUID(B)) == "POST /api/v1/ws-tickets"


async def test_what_ends_while_the_connection_is_open(
    cluster: None,
    live: tuple[Live, int],
    person: Person,
    listen: Open,
    team: UUID,
    owner: asyncpg.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """TC-SEC-21: checked again and again, not only at the beginning."""
    monkeypatch.setattr(module, "RECHECK", 0.1)
    ada = await person("ada@example.test", "ML_ENGINEER", team=team)
    job = (await submit(ada)).json()["id"]
    listener = await listen(ada, f"job:{job}")
    await listener.nothing(0.4)  # nothing ends without a reason
    await owner.execute(
        "UPDATE nexus.memberships SET team_id = NULL, role_id = 'VIEWER' WHERE team_id = $1", team
    )
    await owner.execute("DELETE FROM nexus.job_events; DELETE FROM nexus.jobs")
    assert await listener.next() == {"type": "refused", "topic": f"job:{job}", "code": "NOT_FOUND"}
    await owner.execute("DELETE FROM nexus.memberships")
    assert await listener.end() == 4401

    bob = await person("bob@example.test", "VIEWER")
    listener = await listen(bob, "jobs")
    await owner.execute("UPDATE nexus.sessions SET revoked_at = now()")
    assert await listener.end() == 4401
    root = await person("root@example.test", admin=True)
    root.headers["X-Org-Id"] = B
    listener, unused = await listen(root, "jobs"), await ticket_of(root)
    await owner.execute("UPDATE nexus.users SET is_super_admin = false")
    assert await listener.end() == 4401
    assert await refused(listen, root, unused)


async def test_a_ticket_of_an_ended_session(person: Person, listen: Open, owner: asyncpg.Connection) -> None:
    ada = await person("ada@example.test", "VIEWER")
    ticket = await ticket_of(ada)
    await owner.execute("UPDATE nexus.sessions SET revoked_at = now()")
    assert await refused(listen, ada, ticket)


async def test_without_redis_nobody_waits_for_updates_that_cannot_come(
    live: tuple[Live, int], person: Person, listen: Open, redis: Redis
) -> None:
    ada = await person("ada@example.test", "VIEWER")
    listener = await listen(ada, "jobs")
    await redis.client_kill_filter(_type="pubsub")  # like a restart: what was said meanwhile is lost
    assert await listener.end() == 1013
    ticket = await ticket_of(ada)
    assert await refused(listen, ada, ticket)  # not before the server hears everything again
    async with asyncio.timeout(5):
        while not live[0].hub.hears:
            await asyncio.sleep(0.05)
    listener = await listen(ada, "jobs")
    await redis.publish(CHANNEL, "nonsense")
    await redis.publish(CHANNEL, '{"entity": "job"}')
    await redis.publish(CHANNEL, hint().dump())
    assert (await listener.next())["type"] == "changed"


async def test_redis_away(live: tuple[Live, int], person: Person, monkeypatch: pytest.MonkeyPatch) -> None:
    ada = await person("ada@example.test", "VIEWER")
    nobody = connect("redis://127.0.0.1:1/0")
    monkeypatch.setattr(live[0]._tickets, "_redis", nobody)
    address = f"http://127.0.0.1:{live[1]}{PREFIX}"
    async with httpx.AsyncClient(base_url=address, headers=ada.headers) as direct:
        answer = await direct.post("/ws-tickets")
    assert (answer.status_code, answer.json()["code"]) == (503, "NOT_READY")
    announcer, began = Announcer(nobody), time.monotonic()
    for _ in range(500):
        await announcer(hint())
    assert time.monotonic() - began < 1  # events go on without Redis
    await announcer.close()


async def test_a_client_that_asks_too_much_or_reads_too_little(
    live: tuple[Live, int], person: Person, listen: Open, monkeypatch: pytest.MonkeyPatch
) -> None:
    ada = await person("ada@example.test", "VIEWER")
    for wrong in ("", "{", '{"op": "subscribe"}', '{"op": "shout", "topics": ["jobs"]}', b"\x00"):
        listener = await listen(ada)
        await listener.socket.send(wrong)
        assert await listener.end() == 1008, wrong
    listener = await listen(ada)
    await listener.socket.send("x" * 20_000)
    assert await listener.end() == 1009

    listener = await listen(ada, "jobs")
    [connection] = live[0].hub._connections
    same = hint()
    for version in range(5000):  # many changes of one thing are one message
        connection.offer(hint(id=same.id, key=same.key, version=version))
    assert (await listener.next())["version"] == 4999
    for _ in range(module.MOST_WAITING):
        connection.offer(hint())
    assert await listener.end() == 1013

    monkeypatch.setattr(module, "MOST_CONNECTIONS", 2)
    kept = [await listen(ada), await listen(ada)]
    assert await refused(listen, ada, await ticket_of(ada))
    await kept[0].socket.close()
    async with asyncio.timeout(3):
        while len(live[0].hub._connections) > 1:
            await asyncio.sleep(0.01)
    await listen(ada)

    monkeypatch.setattr(module, "MOST_TOPICS", 1)
    await kept[1].ask("jobs", "cluster")
    assert (await kept[1].next())["type"] == "refused"


async def test_too_many_messages(person: Person, listen: Open) -> None:
    ada = await person("ada@example.test", "VIEWER")
    listener = await listen(ada)
    with pytest.raises(websockets.ConnectionClosed):
        for _ in range(module.MESSAGES.per_minute + 50):
            await listener.ask("jobs", op="unsubscribe")
            await asyncio.sleep(0)
        await listener.end()
        raise listener.socket.protocol.close_exc
    assert listener.socket.close_code == 1008


async def test_a_quiet_connection_says_that_it_is_alive(
    person: Person, listen: Open, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "ALIVE", 0.1)
    listener = await listen(await person("ada@example.test", "VIEWER"))
    assert [await listener.next(), await listener.next()] == [{"type": "alive"}] * 2


async def test_no_ticket_in_the_log(
    person: Person, listen: Open, live: tuple[Live, int], capsys: pytest.CaptureFixture[str]
) -> None:
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    try:
        configure_logging("api", "INFO")
        ada = await person("ada@example.test", "VIEWER")
        ticket = await ticket_of(ada)
        listener = await listen(ada, ticket=ticket)
        assert await refused(listen, ada, ticket)
        await listener.socket.close()
        async with asyncio.timeout(3):
            while live[0].hub._connections:
                await asyncio.sleep(0.01)
    finally:
        root.handlers[:] = handlers
        root.setLevel(level)
    out = capsys.readouterr().out
    assert "live connection ended" in out
    assert "live connection refused" in out
    assert ticket not in out
