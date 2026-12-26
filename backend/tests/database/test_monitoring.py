"""The cluster in numbers: capacity, allocated and utilized are three things, and each caller sees the own part."""

from typing import Any
from uuid import UUID

import asyncpg
import pytest

from .conftest import A, B, Person

GB = 2**30


@pytest.fixture
async def cluster(api_engine: object, owner: asyncpg.Connection) -> None:
    """Node a gets three GPUs, and four shared nodes join in other states."""
    await owner.execute("""
        UPDATE nexus.nodes SET state = 'READY', cpu_total_millis = 8000, cpu_allocatable_millis = 7000, cpu_allocated_millis = 500,
          mem_total_bytes = 16 * 1024^3::bigint, mem_allocatable_bytes = 14 * 1024^3::bigint, mem_available_bytes = 9 * 1024^3::bigint;
        UPDATE nexus.gpus SET health = 'HEALTHY', utilization_pct = 40, mem_used_bytes = 100;
        INSERT INTO nexus.gpus (node_id, uuid, device_index, model, mem_total_bytes, health, utilization_pct, mem_used_bytes)
          SELECT id, 'GPU-idle', 1, 'm', 1000, 'HEALTHY'::nexus.gpu_health, 0, 20 FROM nexus.nodes WHERE hostname = 'node-a'
          UNION ALL SELECT id, 'GPU-ill', 2, 'm', 1000, 'UNHEALTHY', NULL, NULL FROM nexus.nodes WHERE hostname = 'node-a';
        INSERT INTO nexus.nodes (pool_id, hostname, state, cordoned, simulated, cpu_total_millis, cpu_allocatable_millis, mem_total_bytes, mem_allocatable_bytes, mem_available_bytes)
          SELECT pool_id, s.name, s.state::nexus.node_state, s.cordoned, s.simulated, 1000, 1000, 1024^3::bigint, 1024^3::bigint, 5
          FROM nexus.nodes, (VALUES ('lost', 'LOST', false, false), ('cordoned', 'READY', true, true), ('late', 'SUSPECT', false, true),
            ('gone', 'REMOVED', false, false)) s (name, state, cordoned, simulated) WHERE hostname = 'node-a';
        INSERT INTO nexus.gpus (node_id, uuid, device_index, model, mem_total_bytes, health, utilization_pct, mem_used_bytes)
          SELECT id, 'GPU-' || hostname, 0, 'm', 1000, 'HEALTHY', 100, 1000 FROM nexus.nodes WHERE hostname IN ('lost', 'gone');""")


async def metrics(client: Any) -> dict[str, Any]:
    answer = await client.get("/metrics/cluster")
    assert answer.status_code == 200, answer.text
    return dict(answer.json())


async def test_three_different_measures(cluster: None, person: Person) -> None:
    found = await metrics(await person("v@example.test", "VIEWER"))
    # node-b belongs to another organization, and the removed node counts nowhere
    assert found["nodes_by_state"] == {"READY": 2, "LOST": 1, "SUSPECT": 1}
    assert found["cpu_millis"] == {"total": 11000, "allocatable": 7000, "allocated": 500}
    assert found["memory_bytes"] == {
        "total": 19 * GB, "allocatable": 14 * GB, "allocated": 0, "available": 9 * GB + 10,
    }  # fmt: skip
    assert found["gpus"] == {"total": 4, "allocatable": 2, "allocated": 0}
    # The mean of 40 and 0: neither the ill GPU without a value nor the lost one counts.
    assert (found["gpus_measured"], found["gpu_utilization_pct"], found["gpu_memory_used_bytes"]) == (
        2,
        20,
        120,
    )
    assert found["simulated_share"] == 0.5
    everything = await person("root@example.test", admin=True)
    everything.headers["X-Org-Id"] = B
    assert (await metrics(everything))["nodes_by_state"]["READY"] == 3


async def test_what_nobody_measures_is_missing(
    cluster: None, person: Person, owner: asyncpg.Connection
) -> None:
    reader = await person("v@example.test", "VIEWER")
    await owner.execute("UPDATE nexus.gpus SET utilization_pct = NULL, mem_used_bytes = NULL")
    found = await metrics(reader)
    assert found["gpus_measured"] == 0
    assert found.keys().isdisjoint({"gpu_utilization_pct", "gpu_memory_used_bytes"})
    await owner.execute("UPDATE nexus.nodes SET state = 'REMOVED'")
    found = await metrics(reader)
    assert (found["nodes_by_state"], found["simulated_share"]) == ({}, 0)
    assert found["gpus"] == {"total": 0, "allocatable": 0, "allocated": 0}
    assert "available" not in found["memory_bytes"]


async def test_only_the_jobs_the_caller_may_read(
    cluster: None, person: Person, owner: asyncpg.Connection, team: UUID
) -> None:
    other = await owner.fetchval(
        "INSERT INTO nexus.teams (org_id, name) VALUES ($1, 'x') RETURNING id", UUID(A)
    )
    await owner.execute("SET session_replication_role = replica; DELETE FROM nexus.job_events")
    copy = """INSERT INTO nexus.jobs (org_id, team_id, queue_id, submitted_by, name, type, spec, spec_hash, fingerprint, cpu_millis, mem_bytes, state, finished_at)
        SELECT org_id, $2, queue_id, submitted_by, name, type, spec, spec_hash, fingerprint, 1, 1, $3::text::nexus.job_state, now() - $4::text::interval
        FROM nexus.jobs WHERE org_id = $1 AND state = 'SUBMITTED' LIMIT 1"""
    for owns, state, age in (
        (team, "FAILED", "23 hours"),
        (team, "FAILED", "25 hours"),
        (other, "COMPLETED", "1 minute"),
        (other, "RUNNING", None),
    ):
        await owner.execute(copy, UUID(A), owns, state, age)
    engineer = await person("e@example.test", "ML_ENGINEER", team=team)
    assert (await metrics(engineer))["jobs_by_state"] == {"SUBMITTED": 1, "FAILED": 1}
    admin = await person("o@example.test", "ORG_ADMIN")
    assert (await metrics(admin))["jobs_by_state"] == {
        "SUBMITTED": 1,
        "RUNNING": 1,
        "COMPLETED": 1,
        "FAILED": 1,
    }
    alone = await person("root@example.test", admin=True)
    refused = await alone.get("/metrics/cluster")
    assert (refused.status_code, refused.json()["code"]) == (400, "ORGANIZATION_REQUIRED")
