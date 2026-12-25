"""TC-INT-07: a change, its event and its audit entry are saved together or not at all."""

import asyncio
from uuid import UUID

import asyncpg
import pytest
from events_for_tests import TeamRenamed
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.platform.logging import log_context
from nexus.platform.uow import Actor, Transaction, UnitOfWork

from .conftest import A, B

ORG_A, ORG_B = UUID(A), UUID(B)
ACTOR = Actor("USER", "someone", org_id=ORG_A, source_ip="192.0.2.7")
COUNT = """SELECT (SELECT count(*) FROM nexus.teams WHERE name = 'new'), (SELECT count(*) FROM nexus.outbox_events),
    (SELECT count(*) FROM nexus.audit_logs WHERE action = 'team.rename')"""


async def rename(tx: Transaction, name: str = "new") -> None:
    team = (
        await tx.connection.execute(text("UPDATE nexus.teams SET name = :n RETURNING id"), {"n": name})
    ).scalar_one()
    tx.emit(TeamRenamed(name=name), entity_id=team, entity_version=2)
    tx.audit("team.rename", "team", team, detail={"name": name, "password": "hunter22"})


async def test_all_or_nothing(api_engine: AsyncEngine, owner: asyncpg.Connection) -> None:
    uow = UnitOfWork(api_engine)
    with pytest.raises(RuntimeError):
        async with uow(ACTOR) as tx:
            await rename(tx)
            await tx.flush()  # the event and the audit entry are written already
            raise RuntimeError
    assert tuple(await owner.fetchrow(COUNT) or ()) == (0, 0, 0)

    trace = "4bf92f3577b34da6a3ce929d0e0e4736"
    with log_context(trace_id=trace):
        async with uow(ACTOR) as tx:
            await rename(tx)
    assert tuple(await owner.fetchrow(COUNT) or ()) == (1, 1, 1)  # one row: the team of B is not touched
    event = await owner.fetchrow("SELECT * FROM nexus.outbox_events")
    audit = await owner.fetchrow(
        "SELECT *, detail->>'password' AS hidden FROM nexus.audit_logs WHERE action = 'team.rename'"
    )
    assert event
    assert audit
    assert (event["org_id"], event["type"], event["trace_id"]) == (ORG_A, "test.renamed.v1", trace)
    assert (event["topic"], event["published_at"]) == ("nexus.platform", None)
    assert (audit["org_id"], audit["actor_id"], str(audit["source_ip"])) == (ORG_A, "someone", "192.0.2.7")
    assert (audit["trace_id"], audit["outcome"], audit["hidden"]) == (trace, "SUCCESS", "[REDACTED]")


async def test_an_event_that_cannot_be_saved_undoes_the_change(
    api_engine: AsyncEngine, owner: asyncpg.Connection
) -> None:
    await owner.execute("ALTER TABLE nexus.outbox_events ADD CHECK (type <> 'test.renamed.v1') NOT VALID")
    with pytest.raises(DBAPIError):
        async with UnitOfWork(api_engine)(ACTOR) as tx:
            await rename(tx)
    assert tuple(await owner.fetchrow(COUNT) or ()) == (0, 0, 0)


async def test_the_tenant_ends_with_the_transaction(api_engine: AsyncEngine) -> None:
    uow = UnitOfWork(api_engine)
    teams = text("SELECT count(*), min(org_id::text) FROM nexus.teams")
    for org, name in ((ORG_A, A), (ORG_B, B)):
        async with uow(Actor("USER", "x", org_id=org)) as tx:
            assert tuple((await tx.connection.execute(teams)).one()) == (1, name)
        async with (
            api_engine.connect() as connection
        ):  # the same connection of the pool, without a unit of work
            assert tuple((await connection.execute(teams)).one()) == (0, None)
        async with uow(Actor("USER", "x")) as tx:
            assert tuple((await tx.connection.execute(teams)).one()) == (0, None)


async def test_a_deadlock_is_repeated_and_nothing_is_written_twice(
    api_engine: AsyncEngine, owner: asyncpg.Connection
) -> None:
    await owner.execute(f"INSERT INTO nexus.teams (org_id, name) VALUES ('{A}', 'second')")
    ids = [r["id"] for r in await owner.fetch(f"SELECT id FROM nexus.teams WHERE org_id = '{A}' ORDER BY id")]
    uow, runs, both = UnitOfWork(api_engine), [0, 0], asyncio.Barrier(2)
    lock = text("UPDATE nexus.teams SET fair_share_weight = fair_share_weight + 1 WHERE id = :id")

    async def worker(number: int) -> int:
        async def work(tx: Transaction) -> int:
            runs[number] += 1
            order = ids if number == 0 else ids[::-1]
            await tx.connection.execute(lock, {"id": order[0]})
            if runs[number] == 1:
                await both.wait()  # both hold one row now and want the other
            await tx.connection.execute(lock, {"id": order[1]})
            tx.emit(TeamRenamed(name="x"), entity_id=order[0], entity_version=1)
            return number

        return await uow.run(ACTOR, work)

    assert tuple(await asyncio.gather(worker(0), worker(1))) == (0, 1)
    assert sorted(runs) == [1, 2]
    assert await owner.fetchval("SELECT count(*) FROM nexus.outbox_events") == 2
    assert await owner.fetchval(f"SELECT sum(fair_share_weight) FROM nexus.teams WHERE org_id = '{A}'") == 6


async def test_other_errors_are_not_repeated(api_engine: AsyncEngine) -> None:
    runs = 0

    async def work(tx: Transaction) -> None:
        nonlocal runs
        runs += 1
        await tx.connection.execute(text("SELECT 1/0"))

    with pytest.raises(DBAPIError):
        await UnitOfWork(api_engine).run(ACTOR, work)
    assert runs == 1
