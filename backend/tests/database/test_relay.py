"""Delivery of events: order, repetition, dead letters, and no loss when a process is killed (FR-EVT-01)."""

import asyncio
import os
import signal
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from uuid import UUID, uuid4

import asyncpg
import pytest
from events_for_tests import TeamRenamed
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.platform import relay as module
from nexus.platform.events import Envelope
from nexus.platform.housekeeping import housekeeping
from nexus.platform.loops import Loop
from nexus.platform.relay import Consumer, PermanentError, Relay
from nexus.platform.uow import Actor, Transaction, UnitOfWork

from .conftest import A

TYPES = frozenset({TeamRenamed.type})
SYSTEM_ACTOR = Actor("SYSTEM", "test", org_id=UUID(A))
Apply = Callable[[Transaction, Envelope], Awaitable[None]]


async def emit(engine: AsyncEngine, *names: str, key: UUID | None = None) -> None:
    async with UnitOfWork(engine)(SYSTEM_ACTOR) as tx:
        for version, name in enumerate(names, 1):
            tx.emit(TeamRenamed(name=name), entity_id=key or uuid4(), entity_version=version)


def collect(seen: list[str]) -> Apply:
    async def apply(_: Transaction, event: Envelope) -> None:
        seen.append(event.data["name"])

    return apply


@pytest.fixture(autouse=True)
def _no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(module, "DELAYS", (0, 0, 0, 0, 0))


async def test_events_arrive_in_order_and_once(
    worker_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "BATCH", 7)
    names, seen, other = [str(n) for n in range(30)], list[str](), list[str]()
    await emit(worker_engine, *names)
    consumers = [
        Consumer("one", TYPES, collect(seen)),
        Consumer("two", TYPES, collect(other)),
        Consumer("none", frozenset({"other.type.v1"}), collect(seen)),
    ]
    assert await Relay(worker_engine, consumers).round() == 30
    assert (seen, other) == (names, names)
    assert await Relay(worker_engine, consumers).round() == 0
    assert seen == names


async def test_a_failure_holds_back_only_its_own_key(
    worker_engine: AsyncEngine, owner: asyncpg.Connection
) -> None:
    seen, broken = list[str](), True

    async def apply(_: Transaction, event: Envelope) -> None:
        if event.data["name"] == "a1" and broken:
            raise OSError("away")
        seen.append(event.data["name"])

    await emit(worker_engine, "a1", "a2", key=uuid4())
    await emit(worker_engine, "b1", "b2", key=uuid4())
    healthy: list[str] = []
    relay = Relay(
        worker_engine, [Consumer("weak", TYPES, apply), Consumer("strong", TYPES, collect(healthy))]
    )
    assert await relay.round() == 2
    assert seen == ["b1", "b2"]
    broken = False
    assert await relay.round() == 2
    assert seen == ["b1", "b2", "a1", "a2"]
    assert healthy == ["a1", "b1", "b2", "a2"]  # a1 is not repeated for the consumer that had handled it
    assert await owner.fetchval("SELECT max(attempts) FROM nexus.outbox_events") == 2


async def test_dead_letters(worker_engine: AsyncEngine, owner: asyncpg.Connection) -> None:
    tried: list[str] = []

    async def apply(_: Transaction, event: Envelope) -> None:
        tried.append(event.data["name"])
        if event.data["name"] == "bad":
            raise OSError("away")
        if event.data["name"] == "never":
            raise PermanentError("unknown team")

    await emit(worker_engine, "bad", "never", "good", key=uuid4())
    relay = Relay(worker_engine, [Consumer("c", TYPES, apply)])
    assert [await relay.round() for _ in range(7)] == [0, 0, 0, 0, 0, 3, 0]
    assert tried == ["bad"] * 6 + ["never", "good"]
    rows = await owner.fetch(
        "SELECT *, payload #>> '{data,name}' AS name FROM nexus.dead_letter_events ORDER BY id"
    )
    assert [(r["name"], r["error"], r["attempts"]) for r in rows] == [
        ("bad", "OSError: away", 6),
        ("never", "PermanentError: unknown team", 1),
    ]
    assert await owner.fetchval("SELECT count(*) FROM nexus.processed_events") == 1


async def test_a_repetition_waits(worker_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(module, "DELAYS", (0.3, 0.3))
    tried = 0

    async def apply(_: Transaction, __: Envelope) -> None:
        nonlocal tried
        tried += 1
        raise OSError

    await emit(worker_engine, "x")
    relay = Relay(worker_engine, [Consumer("c", TYPES, apply)])
    await relay.round()
    await relay.round()
    assert tried == 1
    await asyncio.sleep(0.35)
    await relay.round()
    assert tried == 2


async def test_only_one_relay_works_at_a_time(worker_engine: AsyncEngine, owner: asyncpg.Connection) -> None:
    begun, release, seen = asyncio.Event(), asyncio.Event(), list[str]()

    async def slow(_: Transaction, event: Envelope) -> None:
        begun.set()
        await release.wait()
        seen.append(event.data["name"])

    await emit(worker_engine, "x")
    first = asyncio.create_task(Relay(worker_engine, [Consumer("c", TYPES, slow)]).round())
    await begun.wait()
    second = Relay(worker_engine, [Consumer("c", TYPES, collect(seen))])
    assert await second.round() == 0
    release.set()
    assert await first == 1
    await emit(worker_engine, "y")
    assert await second.round() == 1  # the first one has given up its lock
    assert seen == ["x", "y"]
    # The second one did not even try: the note of handled events would have stopped it only afterwards.
    assert await owner.fetchval("SELECT max(attempts) FROM nexus.outbox_events") == 1


async def test_a_commit_wakes_the_loop(worker_engine: AsyncEngine, owner: asyncpg.Connection) -> None:
    seen: list[str] = []
    relay = Relay(worker_engine, [Consumer("c", TYPES, collect(seen))])

    async def deliver() -> None:
        await relay.listen(loop.wake)
        await relay.round()

    async def arrived(count: int) -> None:
        async with asyncio.timeout(5):
            while len(seen) < count:
                await asyncio.sleep(0.01)

    loop = Loop("outbox", 60, deliver, relay.close)  # without the notification, it would take a minute
    task = asyncio.create_task(loop.run())
    await asyncio.sleep(0.3)
    await emit(worker_engine, "x")
    await arrived(1)
    # The listening connection is lost: the next round opens a new one.
    lost = "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity WHERE query LIKE 'LISTEN%' AND datname = current_database()"
    assert await owner.fetchval(lost) == 1
    await asyncio.sleep(0.2)
    loop.wake()
    await asyncio.sleep(0.3)
    await emit(worker_engine, "y")
    await arrived(2)
    loop.stop()
    await asyncio.wait_for(task, 5)
    assert await owner.fetchval(lost) == 0


@pytest.mark.parametrize(
    ("point", "saved"),
    [
        ("before the commit", 0),
        ("after the commit", 1),
        ("inside the consumer", 1),
        ("handled, not marked", 1),
    ],
)
async def test_a_killed_process_loses_and_repeats_nothing(
    point: str, saved: int, database: str, worker_engine: AsyncEngine, owner: asyncpg.Connection
) -> None:
    await owner.execute(
        "CREATE TABLE changes (n int); CREATE TABLE effects (id uuid); GRANT ALL ON changes, effects TO nexus_system"
    )
    script, tests = Path(__file__).with_name("crash.py"), Path(__file__).parents[1]
    environment = os.environ | {"PYTHONPATH": f"{tests}:{os.environ.get('PYTHONPATH', '')}"}
    process = await asyncio.create_subprocess_exec(
        sys.executable, str(script), database, point, env=environment
    )
    assert await process.wait() == -signal.SIGKILL

    async def apply(tx: Transaction, event: Envelope) -> None:
        await tx.connection.execute(text("INSERT INTO public.effects VALUES (:id)"), {"id": event.id})

    # PostgreSQL notices the lost process and frees its lock within moments.
    relay = Relay(worker_engine, [Consumer("test", TYPES, apply)])
    async with asyncio.timeout(10):
        while await owner.fetchval("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory'"):
            await asyncio.sleep(0.05)
    assert await relay.round() == saved
    counts = "SELECT (SELECT count(*) FROM changes), (SELECT count(*) FROM nexus.outbox_events WHERE published_at IS NOT NULL), (SELECT count(*) FROM effects)"
    assert tuple(await owner.fetchrow(counts) or ()) == (saved, saved, saved)


async def test_housekeeping(worker_engine: AsyncEngine, owner: asyncpg.Connection) -> None:
    await emit(worker_engine, "new", "old", "waiting")
    await owner.execute(
        "UPDATE nexus.outbox_events SET published_at = now() - CASE payload #>> '{data,name}' WHEN 'old'"
        " THEN interval '8 days' ELSE interval '6 days' END WHERE payload #>> '{data,name}' <> 'waiting'"
    )
    await owner.execute(
        "INSERT INTO nexus.processed_events VALUES ('c', uuidv7(), now() - interval '31 days'), ('c', uuidv7(), now() - interval '29 days')"
    )
    newest = "SELECT max(relname) FROM pg_class WHERE relname ~ '^audit_logs_[0-9]{6}$'"
    expected = await owner.fetchval(newest)
    await owner.execute(f"DROP TABLE nexus.{expected}")
    await asyncio.gather(housekeeping(worker_engine), housekeeping(worker_engine))
    assert await owner.fetchval(newest) == expected
    left = await owner.fetch("SELECT payload #>> '{data,name}' AS n FROM nexus.outbox_events ORDER BY id")
    assert [r["n"] for r in left] == ["new", "waiting"]
    assert await owner.fetchval("SELECT count(*) FROM nexus.processed_events") == 1
