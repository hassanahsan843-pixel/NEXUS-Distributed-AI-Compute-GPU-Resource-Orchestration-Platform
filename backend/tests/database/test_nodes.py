"""TC-INT-03 to TC-INT-05: what agents report is stored and shown, and lost nodes are noticed."""

import asyncio
import json
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import pytest
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.platform import worker_pb2 as pb
from nexus.platform.uow import UnitOfWork
from nexus.resource.service import Liveness, Nodes

from .agent_client import Agent, Code, NewToken, inventory, refusal
from .conftest import Person

GB = 2**30
HEALTHY, UNHEALTHY = pb.GPU_HEALTH_HEALTHY, pb.GPU_HEALTH_UNHEALTHY


def gpu(number: int, name: str = "GPU-real") -> pb.Gpu:
    return pb.Gpu(
        uuid=f"{name}-{number}",
        index=number,
        model="RTX A2000",
        architecture="Ampere",
        memory_total_bytes=12 * GB,
        driver_version="580.1",
        cuda_version="13.0",
    )


def full(count: int = 2, version: int = 1, host: str = "node-1", name: str = "GPU-real", **more: Any) -> Any:
    return inventory(host, version, gpus=[gpu(i, name) for i in range(count)], **more)


def beat(*samples: pb.GpuSample, version: int = 1, reconciled: bool = True) -> pb.Heartbeat:
    return pb.Heartbeat(
        inventory_version=version,
        memory_available_bytes=9 * GB,
        disk_free_bytes=70 * GB,
        gpus=samples,
        containers_reconciled=reconciled,
    )


def sample(number: int, health: Any = HEALTHY, name: str = "GPU-real", **values: Any) -> pb.GpuSample:
    return pb.GpuSample(uuid=f"{name}-{number}", health=health, **values)


async def state(owner: asyncpg.Connection, node: UUID) -> str:
    return str(await owner.fetchval("SELECT state::text FROM nexus.nodes WHERE id = $1", node))


async def events(owner: asyncpg.Connection, kind: str) -> list[dict[str, Any]]:
    rows = await owner.fetch("SELECT payload FROM nexus.outbox_events WHERE type = $1 ORDER BY id", kind)
    return [json.loads(row[0]) for row in rows]


async def silent(owner: asyncpg.Connection, seconds: float, nodes: Sequence[UUID]) -> None:
    await owner.execute(
        "UPDATE nexus.nodes SET last_heartbeat_at = now() - make_interval(secs => $1) WHERE id = ANY($2)",
        seconds, list(nodes),
    )  # fmt: skip


@pytest.fixture
def watch(worker_engine: AsyncEngine) -> Liveness:
    """As if it had run for a long time."""
    made = Liveness(UnitOfWork(worker_engine), timedelta(seconds=15), timedelta(seconds=45))
    made._last = datetime.now(UTC)
    return made


async def test_everything_reported_is_shown(
    agent: Agent, token: NewToken, owner: asyncpg.Connection, person: Person
) -> None:
    node, identity = await agent.register(await token())
    reader = await person("viewer@example.test", "VIEWER")
    link = pb.GpuLink(gpu_a=0, gpu_b=1, kind=pb.GpuLink.KIND_NVLINK)
    found = full(
        links=[link],
        disk_total_bytes=100 * GB,
        cpu_allocatable_millis=7000,
        labels={"zone": "b"},
        memory_allocatable_bytes=14 * GB,
    )
    async with agent.stream(identity, found) as stream:
        assert await state(owner, node) == "REGISTERING"  # the inventory alone is not enough
        before = (await reader.get(f"/nodes/{node}")).json()
        assert "available" not in before["memory_bytes"]
        assert "utilization_pct" not in before["gpus"][0]
        await stream.stored(1, heartbeat=beat(sample(0), sample(1), reconciled=False))
        assert await state(owner, node) == "REGISTERING"
        measured = sample(
            0, memory_used_bytes=0, utilization_pct=33.33, temperature_c=51.5, power_watts=12.25
        )
        await stream.stored(2, heartbeat=beat(measured, sample(1)))
    shown = (await reader.get(f"/nodes/{node}")).json()
    assert (shown["state"], shown["hostname"], shown["simulated"]) == ("READY", "node-1", False)
    assert shown["cpu_millis"] == {"total": 8000, "allocatable": 7000, "allocated": 0}
    assert shown["memory_bytes"] == {
        "total": 16 * GB, "allocatable": 14 * GB, "allocated": 0, "available": 9 * GB,
    }  # fmt: skip
    assert (shown["disk_free_bytes"], shown["labels"]) == (70 * GB, {"zone": "b"})
    assert 0 <= shown["heartbeat_age_seconds"] < 10
    first, second = shown["gpus"]
    assert (first["uuid"], first["model"], first["architecture"]) == ("GPU-real-0", "RTX A2000", "Ampere")
    assert (first["memory_total_bytes"], first["memory_used_bytes"]) == (12 * GB, 0)  # measured, and zero
    assert (first["utilization_pct"], first["temperature_c"], first["power_watts"]) == (33.33, 51.5, 12.25)
    assert (first["health"], first["allocated"], first["simulated"]) == ("HEALTHY", False, False)
    # What the driver does not tell is absent, never zero.
    assert not {"memory_used_bytes", "utilization_pct", "temperature_c", "power_watts"} & second.keys()
    assert (await reader.get(f"/gpus/{first['id']}")).json() == first
    topology = await owner.fetchval("SELECT topology FROM nexus.nodes WHERE id = $1", node)
    assert json.loads(topology) == {"links": [{"gpu_a": 0, "gpu_b": 1, "kind": "NVLINK"}]}
    (event,) = await events(owner, "node.state_changed.v1")
    assert (event["entity_id"], event["entity_version"]) == (str(node), 2)
    assert event["data"] == {"from_state": "REGISTERING", "to_state": "READY"}


async def test_lists_have_filters_and_pages(
    agent: Agent, token: NewToken, owner: asyncpg.Connection, person: Person
) -> None:
    for number in range(3):
        name = f"node-{number}"
        real = number > 0
        value = await token("shared") if real else await token("sim", "SIMULATED")
        _, identity = await agent.register(value, name, simulated=not real)
        async with agent.stream(identity, full(2, host=name, name=f"GPU-n{number}", simulated=not real)):
            pass
    reader = await person("viewer@example.test", "VIEWER")

    async def names(query: str) -> list[str]:
        return [n["hostname"] for n in (await reader.get(f"/nodes?{query}")).json()["items"]]

    async def count(query: str) -> int:
        return len((await reader.get(f"/gpus?{query}")).json()["items"])

    assert await names("") == ["node-a", "node-0", "node-1", "node-2"]  # node-b belongs to another one
    assert await names("simulated=true") == ["node-0"]
    assert await names("gpu_model=RTX%20A2000&simulated=false") == ["node-1", "node-2"]
    assert await names("state=READY") == []
    page = (await reader.get("/nodes?limit=3")).json()
    assert await names(f"limit=3&cursor={page['next_cursor']}") == ["node-2"]
    assert [len(n["gpus"]) for n in page["items"]] == [1, 2, 2]
    node = page["items"][1]["id"]
    assert [await count(q) for q in ("", f"node_id={node}", "model=m", "health=MISSING")] == [7, 2, 1, 0]
    assert [await count(f"allocated={v}") for v in ("true", "false")] == [0, 7]
    first = (await reader.get("/gpus?limit=6")).json()
    assert await count(f"limit=6&cursor={first['next_cursor']}") == 1
    for wrong in ("/nodes?state=GONE", "/nodes?cursor=x", "/gpus?health=ill", "/gpus?limit=0"):
        assert (await reader.get(wrong)).status_code == 400, wrong
    await owner.execute("UPDATE nexus.nodes SET state = 'REMOVED' WHERE id = $1", UUID(node))
    assert await names("simulated=true") == []
    assert await names("state=REMOVED") == ["node-0"]
    assert await count("") == 5
    assert (await reader.get(f"/nodes/{node}")).json()["state"] == "REMOVED"
    everything = await person("root@example.test", admin=True)
    assert len((await everything.get("/nodes")).json()["items"]) == 4  # with node-b


async def test_health_and_missing_gpus_make_events(
    agent: Agent, token: NewToken, owner: asyncpg.Connection
) -> None:
    node, identity = await agent.register(await token())
    async with agent.stream(identity, full(2)) as stream:
        await stream.stored(1, heartbeat=beat(sample(0), sample(1)))
        assert await events(owner, "gpu.health_changed.v1") == []
        ill = pb.GpuEvent(uuid="GPU-real-0", health=UNHEALTHY, reason="XID 79\x00 fell off")
        await stream.stored(2, gpu_event=ill)
        await stream.stored(3, heartbeat=beat(sample(0, UNHEALTHY), sample(1)))
        await stream.send(inventory=full(1, version=2))
        await stream.stored(4, heartbeat=beat(sample(0), version=2))
        await stream.send(inventory=full(2, version=3))
        await stream.stored(5, heartbeat=beat(sample(0), sample(1), version=3))
        # An unknown GPU is nothing to store, and nothing to fall over.
        await stream.stored(6, gpu_event=pb.GpuEvent(uuid="GPU-unknown", health=UNHEALTHY))
    found = [
        (e["data"]["uuid"][-1], e["data"]["to_health"], e["entity_version"], e["data"]["reason"])
        for e in await events(owner, "gpu.health_changed.v1")
    ]
    assert found == [
        ("0", "UNHEALTHY", 2, "XID 79  fell off"),
        ("1", "MISSING", 2, "not in the inventory of the node"),
        ("0", "HEALTHY", 3, ""),
        ("1", "HEALTHY", 3, ""),
    ]
    assert await owner.fetchval("SELECT count(*) FROM nexus.gpus WHERE node_id = $1", node) == 2
    keys = await owner.fetch("SELECT DISTINCT partition_key FROM nexus.outbox_events WHERE type LIKE 'gpu.%'")
    assert [str(row[0]) for row in keys] == [str(node)]


async def test_repeated_reports_do_no_harm(agent: Agent, token: NewToken, owner: asyncpg.Connection) -> None:
    node, identity = await agent.register(await token())
    session = uuid4()

    async def used() -> int:
        return int(await owner.fetchval("SELECT mem_used_bytes FROM nexus.gpus WHERE uuid = 'GPU-real-0'"))

    async with agent.stream(identity, full(1), session) as stream:
        await stream.stored(1, heartbeat=beat(sample(0, memory_used_bytes=1)))
        await stream.stored(2, gpu_event=pb.GpuEvent(uuid="GPU-real-0", health=UNHEALTHY))
        await stream.stored(3, heartbeat=beat(sample(0, UNHEALTHY, memory_used_bytes=3)))
    # The confirmation was lost: the same reports come again.
    async with agent.stream(identity, full(1), session) as stream:
        await stream.send(1, heartbeat=beat(sample(0, memory_used_bytes=1)))
        assert (await stream.read()).ack.up_to_sequence == 3
        assert await used() == 3
        await stream.send(2, gpu_event=pb.GpuEvent(uuid="GPU-real-0", health=HEALTHY))
        await stream.stored(4, heartbeat=beat(sample(0, UNHEALTHY, memory_used_bytes=4)))
        assert await used() == 4
    # A new process of the agent counts from the beginning.
    async with agent.stream(identity, full(1)) as stream:
        await stream.stored(1, heartbeat=beat(sample(0, UNHEALTHY, memory_used_bytes=5)))
        assert await used() == 5
    assert len(await events(owner, "gpu.health_changed.v1")) == 1
    assert await state(owner, node) == "READY"


async def test_only_the_newest_connection_reports(agent: Agent, token: NewToken) -> None:
    _, identity = await agent.register(await token())
    async with agent.stream(identity, full(1)) as old, agent.stream(identity, full(1)) as new:
        await new.stored(1, heartbeat=beat(sample(0)))
        await old.send(1, heartbeat=beat(sample(0)))
        code, text = await refusal(old.read())
        assert (code, "newer connection" in text) == (Code.FAILED_PRECONDITION, True)
        await new.stored(2, heartbeat=beat(sample(0)))


async def test_unusable_reports_end_nothing(
    agent: Agent, token: NewToken, owner: asyncpg.Connection, caplog: pytest.LogCaptureFixture
) -> None:
    node, identity = await agent.register(await token())
    async with agent.stream(identity, full(2)) as stream:
        strange = (
            sample(0, utilization_pct=float("nan")),
            sample(0, utilization_pct=101),
            sample(0, power_watts=float("inf")),
            sample(0, memory_used_bytes=-1),
            pb.GpuSample(uuid="GPU-real-0"),
        )
        number = 0
        for number, wrong in enumerate(strange, 1):
            await stream.stored(number, heartbeat=beat(wrong, sample(1, memory_used_bytes=number)))
        assert await owner.fetchval("SELECT mem_used_bytes FROM nexus.gpus WHERE uuid = 'GPU-real-1'") == 5
        assert await owner.fetchval("SELECT sampled_at FROM nexus.gpus WHERE uuid = 'GPU-real-0'") is None
        assert await state(owner, node) == "READY"
        await stream.send(inventory=pb.Inventory(hostname="node-1", version=2))  # without any capacity
        await stream.stored(number + 1, heartbeat=pb.Heartbeat(memory_available_bytes=-1))
        await stream.stored(number + 2, heartbeat=beat(sample(1)))
    assert await owner.fetchval("SELECT cpu_total_millis FROM nexus.nodes WHERE id = $1", node) == 8000
    assert caplog.text.count("a GPU sample is not usable") == 5
    assert caplog.text.count("a report of an agent is not usable") == 2


async def test_an_unknown_inventory_is_asked_for(
    agent: Agent, token: NewToken, owner: asyncpg.Connection
) -> None:
    node, identity = await agent.register(await token())
    async with agent.stream(identity, full(1)) as stream:
        await stream.stored(1, heartbeat=beat(sample(0), version=7))
        assert (await stream.read()).HasField("request_inventory")
        assert await state(owner, node) == "REGISTERING"
        await stream.stored(2, heartbeat=beat(sample(0), version=7))  # asked once, not every time
        await stream.send(inventory=full(1, version=7))
        await stream.stored(3, heartbeat=beat(sample(0), version=7))
        assert await state(owner, node) == "READY"


async def test_a_node_cannot_take_the_gpu_of_another_one(
    agent: Agent, token: NewToken, owner: asyncpg.Connection
) -> None:
    first, one = await agent.register(await token())
    second, two = await agent.register(await token(), "node-2")

    async def holder() -> UUID:
        found: UUID = await owner.fetchval("SELECT node_id FROM nexus.gpus WHERE uuid = 'GPU-real-0'")
        return found

    async with agent.stream(one, full(1)) as stream:
        await stream.stored(1, heartbeat=beat(sample(0)))
    async with agent.stream(two, full(1, host="node-2")) as stream:
        await stream.stored(1, heartbeat=beat(sample(0, UNHEALTHY)))
        await stream.stored(2, gpu_event=pb.GpuEvent(uuid="GPU-real-0", health=UNHEALTHY))
    assert await holder() == first
    assert await events(owner, "gpu.health_changed.v1") == []
    denied = "SELECT count(*) FROM nexus.audit_logs WHERE action = 'gpu.claim' AND outcome = 'DENIED'"
    assert await owner.fetchval(denied) == 1
    # The card was moved: the first node no longer has it.
    async with agent.stream(one, full(0)):
        pass
    async with agent.stream(two, full(1, host="node-2")) as stream:
        await stream.stored(1, heartbeat=beat(sample(0)))
    assert await holder() == second


async def test_a_node_stays_simulated_or_real(agent: Agent, token: NewToken) -> None:
    _, identity = await agent.register(await token())
    hello = pb.Hello(agent_version="1", protocol_version=1, inventory=full(1, simulated=True))
    first = pb.AgentMessage(session_id=str(uuid4()), hello=hello)
    assert (await refusal(agent.connect(identity, first)))[0] == Code.INVALID_ARGUMENT


async def test_nothing_is_confirmed_before_it_is_stored(
    agent: Agent, token: NewToken, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, identity = await agent.register(await token())
    session = uuid4()

    async def away(*_: object) -> None:
        raise OperationalError("SELECT 1", {}, Exception("connection refused"))

    async with agent.stream(identity, full(1), session) as stream:
        with monkeypatch.context() as patch:
            patch.setattr(Nodes, "store", away)
            await stream.send(1, heartbeat=beat(sample(0)))
            assert await refusal(stream.read()) == (Code.UNAVAILABLE, "DEPENDENCY_UNAVAILABLE")
    async with agent.stream(identity, full(1), session) as stream:
        await stream.stored(1, heartbeat=beat(sample(0)))


async def test_a_silent_node_is_suspect_then_lost_and_comes_back(
    agent: Agent, token: NewToken, owner: asyncpg.Connection, watch: Liveness
) -> None:
    """TC-INT-04."""
    node, identity = await agent.register(await token())
    session = uuid4()
    async with agent.stream(identity, full(1), session) as stream:
        await stream.stored(1, heartbeat=beat(sample(0)))
        await watch.round()
        assert await state(owner, node) == "READY"
        for seconds, expected in ((14, "READY"), (16, "SUSPECT"), (44, "SUSPECT")):
            await silent(owner, seconds, [node])
            await watch.round()
            assert await state(owner, node) == expected
        await stream.stored(2, heartbeat=beat(sample(0)))
        assert await state(owner, node) == "READY"
        for _ in range(2):
            await silent(owner, 46, [node])
            await watch.round()
        assert await state(owner, node) == "LOST"
    async with agent.stream(identity, full(1), session) as stream:
        assert await state(owner, node) == "LOST"
        await stream.stored(3, heartbeat=beat(sample(0), reconciled=False))
        assert await state(owner, node) == "LOST"  # its containers are not yet checked
        await stream.stored(4, heartbeat=beat(sample(0)))
        assert await state(owner, node) == "READY"
    changes = await events(owner, "node.state_changed.v1")
    assert [e["data"]["to_state"] for e in changes] == [
        "READY", "SUSPECT", "READY", "SUSPECT", "LOST", "READY",
    ]  # fmt: skip
    assert [e["entity_version"] for e in changes] == [2, 3, 4, 5, 6, 7]


async def ready(agent: Agent, token: NewToken, owner: asyncpg.Connection, count: int) -> list[UUID]:
    """Nodes that are ready, without the work of a registration for each."""
    nodes = [(await agent.register(await token(), f"n-{i}"))[0] for i in range(count)]
    await owner.execute(
        "UPDATE nexus.nodes SET state = 'READY', last_heartbeat_at = now() WHERE id = ANY($1)", nodes
    )
    return nodes


async def states(owner: asyncpg.Connection, nodes: Sequence[UUID]) -> list[str]:
    rows = await owner.fetch("SELECT id, state::text AS s FROM nexus.nodes WHERE id = ANY($1)", list(nodes))
    found = {row["id"]: row["s"] for row in rows}
    return [found[node] for node in nodes]


async def test_a_mass_loss_makes_no_node_lost(
    agent: Agent,
    token: NewToken,
    owner: asyncpg.Connection,
    watch: Liveness,
    caplog: pytest.LogCaptureFixture,
) -> None:
    nodes = await ready(agent, token, owner, 5)
    await silent(owner, 100, nodes[:3])
    for _ in range(4):
        await watch.round()
    assert await states(owner, nodes) == ["SUSPECT"] * 3 + ["READY"] * 2
    assert caplog.text.count("mass loss of heartbeats: no node becomes LOST") == 1  # not every second
    # Most are back. The last one gets the full time again, and is lost only then.
    await owner.execute("UPDATE nexus.nodes SET state = 'READY', last_heartbeat_at = now()"
                        " WHERE id = ANY($1)", nodes[:2])  # fmt: skip
    await watch.round()
    assert await states(owner, nodes) == ["READY"] * 2 + ["SUSPECT"] + ["READY"] * 2
    assert "has ended" in caplog.text
    watch._since -= timedelta(seconds=46)
    await watch.round()
    assert await states(owner, nodes) == ["READY"] * 2 + ["LOST"] + ["READY"] * 2


async def test_after_an_interruption_everyone_gets_the_full_time(
    agent: Agent, token: NewToken, owner: asyncpg.Connection, watch: Liveness, worker_engine: AsyncEngine
) -> None:
    nodes = await ready(agent, token, owner, 1)
    await silent(owner, 300, nodes)
    started = Liveness(UnitOfWork(worker_engine), timedelta(seconds=15), timedelta(seconds=45))
    watch._last -= timedelta(seconds=11)  # the database was away
    for one in (started, watch):
        for _ in range(2):
            await one.round()
        assert await states(owner, nodes) == ["READY"]


async def test_two_watchers_at_once_change_a_state_once(
    agent: Agent, token: NewToken, owner: asyncpg.Connection, watch: Liveness, worker_engine: AsyncEngine
) -> None:
    nodes = await ready(agent, token, owner, 1)
    other = Liveness(UnitOfWork(worker_engine), timedelta(seconds=15), timedelta(seconds=45))
    other._last = datetime.now(UTC)
    await silent(owner, 20, nodes)
    await asyncio.gather(watch.round(), other.round())
    assert await states(owner, nodes) == ["SUSPECT"]
    assert len(await events(owner, "node.state_changed.v1")) == 1


async def test_a_heartbeat_during_the_decision_wins(
    agent: Agent, token: NewToken, owner: asyncpg.Connection, watch: Liveness, worker_engine: AsyncEngine
) -> None:
    nodes = await ready(agent, token, owner, 1)
    await silent(owner, 20, nodes)
    change = owner.transaction()
    await change.start()
    await owner.execute("UPDATE nexus.nodes SET last_heartbeat_at = now() WHERE id = $1", nodes[0])
    deciding = asyncio.create_task(watch.round())  # has read the old time and waits for the row
    for _ in range(200):
        if await owner.fetchval("SELECT count(*) FROM pg_locks WHERE NOT granted"):
            break
        await asyncio.sleep(0.01)
    else:
        raise AssertionError("the watcher did not wait")
    await change.commit()
    await deciding
    assert await states(owner, nodes) == ["READY"]
    assert await events(owner, "node.state_changed.v1") == []
