import asyncio
from uuid import UUID

import asyncpg
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.platform.errors import IdempotencyMismatch, RequestInProgress
from nexus.platform.idempotency import Reply, once
from nexus.platform.uow import Actor, UnitOfWork

from .conftest import A, B

REPEATED = "first-request"


class Client:
    def __init__(self, engine: AsyncEngine, org: str, user: UUID) -> None:
        self.uow, self.actor, self.pause = UnitOfWork(engine), Actor("USER", "u", UUID(org), user), 0.0

    async def create(
        self, name: str, key: str = REPEATED, endpoint: str = "POST /teams", fail: bool = False
    ) -> Reply:
        async with self.uow(self.actor) as tx:

            async def work() -> Reply:
                insert = text("INSERT INTO nexus.teams (org_id, name) VALUES (:o, :n) RETURNING id")
                row = await tx.connection.execute(insert, {"o": self.actor.org_id, "n": name})
                await asyncio.sleep(self.pause)
                if fail:
                    raise RuntimeError
                return Reply(201, {"id": str(row.scalar_one()), "name": name})

            return await once(tx, key=key, endpoint=endpoint, request={"name": name}, work=work)


@pytest.fixture
async def clients(api_engine: AsyncEngine, owner: asyncpg.Connection) -> tuple[Client, Client]:
    a, b = [r["id"] for r in await owner.fetch("SELECT id FROM nexus.users ORDER BY email")]
    return Client(api_engine, A, a), Client(api_engine, B, b)


async def teams(owner: asyncpg.Connection) -> int:
    return int(await owner.fetchval("SELECT count(*) FROM nexus.teams WHERE name <> 'team'"))


async def test_a_repeated_request_gets_the_first_answer(
    clients: tuple[Client, Client], owner: asyncpg.Connection
) -> None:
    a, b = clients
    first = await a.create("x")
    again = await a.create("x")
    assert (first.replayed, again.replayed) == (False, True)
    assert (again.status, again.body) == (201, first.body)
    with pytest.raises(IdempotencyMismatch):
        await a.create("y")
    assert await teams(owner) == 1
    # The same key of another organization, or for another operation, is a different key.
    assert not (await b.create("x")).replayed
    assert not (await a.create("z", endpoint="POST /queues")).replayed


async def test_a_failed_request_can_be_repeated(
    clients: tuple[Client, Client], owner: asyncpg.Connection
) -> None:
    with pytest.raises(RuntimeError):
        await clients[0].create("x", fail=True)
    assert not (await clients[0].create("x")).replayed
    assert await teams(owner) == 1


async def test_simultaneous_requests_do_the_work_once(
    clients: tuple[Client, Client], owner: asyncpg.Connection
) -> None:
    clients[0].pause = 0.2
    replies = await asyncio.gather(*(clients[0].create("x") for _ in range(5)))
    assert sorted(r.replayed for r in replies) == [False, True, True, True, True]
    assert len({r.body["id"] for r in replies}) == 1
    assert await teams(owner) == 1


async def test_a_long_request_is_reported_as_in_progress(clients: tuple[Client, Client]) -> None:
    clients[0].pause = 3  # longer than lock_timeout
    first = asyncio.create_task(clients[0].create("x"))
    await asyncio.sleep(0.3)
    with pytest.raises(RequestInProgress):
        await clients[0].create("x")
    assert not (await first).replayed


async def test_a_key_expires_after_a_day(clients: tuple[Client, Client], owner: asyncpg.Connection) -> None:
    await clients[0].create("x")
    await owner.execute(
        "UPDATE nexus.idempotency_keys SET created_at = now() - interval '23 hours 59 minutes'"
    )
    assert (await clients[0].create("x")).replayed
    await owner.execute("UPDATE nexus.idempotency_keys SET created_at = now() - interval '24 hours 1 minute'")
    assert not (await clients[0].create("y")).replayed
    assert (await clients[0].create("y")).replayed
