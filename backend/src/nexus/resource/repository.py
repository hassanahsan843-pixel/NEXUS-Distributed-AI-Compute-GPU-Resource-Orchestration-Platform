"""SQL of node pools, nodes and GPUs. Only the lists can run with the role of the API."""

import json
from collections.abc import Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Row, text
from sqlalchemy.dialects.postgresql import JSONB

from nexus.platform.uow import Transaction, unique_name
from nexus.resource.certificates import Issued
from nexus.resource.domain import TOKEN_LIFE
from nexus.resource.schemas import (
    FullInventory,
    GpuReport,
    Heartbeat,
    Inventory,
    NodePoolCreate,
    Sample,
)

_POOLS = text(
    "SELECT id, name, provider, org_id AS dedicated_to_org, node_template, min_nodes, max_nodes, schedule"
    " FROM nexus.node_pools WHERE (CAST(:after AS uuid) IS NULL OR id > :after) ORDER BY id LIMIT :limit"
)
_ADD_POOL = text(
    "INSERT INTO nexus.node_pools (org_id, name, provider, node_template, min_nodes, max_nodes)"
    " VALUES (:org, :name, :provider, CAST(CAST(:template AS text) AS jsonb), :min, :max)"
    " RETURNING id, name, provider, org_id AS dedicated_to_org, node_template, min_nodes, max_nodes, schedule"
)
_ORGANIZATION = text("SELECT id FROM nexus.organizations WHERE id = :id AND status <> 'DELETED'")
_POOL = text("SELECT id, org_id, provider, max_nodes FROM nexus.node_pools WHERE id = :id FOR UPDATE")
_ADD_TOKEN = text(
    "INSERT INTO nexus.bootstrap_tokens (pool_id, token_hash, created_by, expires_at)"
    " VALUES (:pool, :hash, :by, now() + :life) RETURNING id, expires_at"
)
# Whoever waits for the lock looks again afterwards and finds the token used.
_TOKEN = text(
    "SELECT id, pool_id FROM nexus.bootstrap_tokens"
    " WHERE token_hash = :hash AND used_at IS NULL AND expires_at > now() FOR UPDATE"
)
_TOKEN_USED = text("UPDATE nexus.bootstrap_tokens SET used_at = now(), used_by_node = :node WHERE id = :id")
_NODE_BY_NAME = text(
    "SELECT id, pool_id, last_heartbeat_at IS NOT NULL AND cert_expires_at > now() AS active"
    " FROM nexus.nodes WHERE hostname = :hostname AND state <> 'REMOVED' FOR UPDATE"
)
_COUNT = text("SELECT count(*) FROM nexus.nodes WHERE pool_id = :pool AND state <> 'REMOVED'")
_ADD_NODE = text(
    "INSERT INTO nexus.nodes (pool_id, org_id, hostname, k8s_node_name, simulated, labels, agent_version,"
    " cpu_total_millis, cpu_allocatable_millis, mem_total_bytes, mem_allocatable_bytes, disk_total_bytes,"
    " network) VALUES (:pool, :org, :hostname, :k8s, :simulated, CAST(CAST(:labels AS text) AS jsonb),"
    " :version, :cpu, :cpu_free, :memory, :memory_free, :disk, CAST(CAST(:network AS text) AS jsonb))"
    " RETURNING id"
)
_FIRST_CERTIFICATE = text(
    "UPDATE nexus.nodes SET cert_serial = :serial, cert_previous_serial = NULL, cert_expires_at = :end"
    " WHERE id = :id"
)
# The certificate used for the renewal stays valid: the answer with the new one can be lost.
_NEXT_CERTIFICATE = text(
    "UPDATE nexus.nodes SET cert_serial = :serial, cert_previous_serial = :used, cert_expires_at = :end"
    " WHERE id = :id AND state <> 'REMOVED' AND :used IN (cert_serial, cert_previous_serial) RETURNING id"
)
# An agent process keeps its session over reconnections, and its numbers go on.
_CONNECTED = text(
    "UPDATE nexus.nodes SET last_heartbeat_at = now(), agent_version = :version,"
    " agent_connection = :connection, agent_session = :session,"
    " agent_sequence = CASE WHEN agent_session = :session THEN agent_sequence ELSE 0 END"
    " WHERE id = :id AND state <> 'REMOVED' AND :used IN (cert_serial, cert_previous_serial)"
    " RETURNING id, hostname, simulated"
)
_INVENTORY = text(
    "UPDATE nexus.nodes SET inventory_version = :version, k8s_node_name = :k8s, cpu_total_millis = :cpu,"
    # What jobs hold already cannot be taken back: the capacity shrinks when they end.
    " cpu_allocatable_millis = greatest(:cpu_free, cpu_allocated_millis), mem_total_bytes = :memory,"
    " mem_allocatable_bytes = greatest(:memory_free, mem_allocated_bytes), disk_total_bytes = :disk,"
    " labels = CAST(CAST(:labels AS text) AS jsonb), network = CAST(CAST(:network AS text) AS jsonb),"
    " topology = CAST(CAST(:topology AS text) AS jsonb) WHERE id = :id"
)
_LOCK_NODE = text(
    "SELECT id, state::text AS state, agent_connection, agent_sequence, inventory_version FROM nexus.nodes"
    " WHERE id = :id FOR UPDATE"
)
_STORED = text("UPDATE nexus.nodes SET agent_sequence = :sequence WHERE id = :id")
_HEARTBEAT = text(
    "UPDATE nexus.nodes SET last_heartbeat_at = now(), mem_available_bytes = :memory, disk_free_bytes = :disk"
    " WHERE id = :id"
)
_ALIVE = text("UPDATE nexus.nodes SET last_heartbeat_at = now() WHERE id = :id")
_GPUS_OF = text(
    "SELECT g.id, g.uuid, g.node_id, g.health::text AS health, n.state::text AS node_state"
    " FROM nexus.gpus g JOIN nexus.nodes n ON n.id = g.node_id"
    " WHERE g.node_id = :node OR g.uuid = ANY(CAST(:uuids AS text[])) ORDER BY g.uuid FOR UPDATE OF g"
)
_ADD_GPU = text(
    "INSERT INTO nexus.gpus (node_id, uuid, device_index, model, architecture, mem_total_bytes,"
    " driver_version, cuda_version) VALUES (:node, :uuid, :index, :model, :architecture,"
    " :memory, :driver, :cuda)"
    " ON CONFLICT (uuid) DO NOTHING"
)
_UPDATE_GPU = text(
    "UPDATE nexus.gpus SET node_id = :node, device_index = :index, model = :model,"
    " architecture = :architecture, mem_total_bytes = :memory, driver_version = :driver,"
    " cuda_version = :cuda WHERE uuid = :uuid"
)
_SAMPLE = text(
    "UPDATE nexus.gpus SET mem_used_bytes = :memory, utilization_pct = :utilization, temperature_c = :heat,"
    " power_watts = :power, sampled_at = now() WHERE node_id = :node AND uuid = :uuid"
)
_GPU_HEALTH = text(
    "UPDATE nexus.gpus SET health = CAST(CAST(:health AS text) AS nexus.gpu_health), version = version + 1"
    " WHERE id = :id RETURNING version"
)
_STATE = text(
    "UPDATE nexus.nodes SET state = CAST(CAST(:to AS text) AS nexus.node_state), state_changed_at = now(),"
    " version = version + 1 WHERE id = :id AND state = CAST(CAST(:from AS text) AS nexus.node_state)"
    " AND (CAST(:heard AS timestamptz) IS NULL OR last_heartbeat_at = :heard) RETURNING version"
)
_NOW = text("SELECT now()")
_WATCHED = text(
    "SELECT id, state::text AS state, last_heartbeat_at FROM nexus.nodes"
    " WHERE state IN ('READY', 'SUSPECT', 'DRAINING') AND last_heartbeat_at IS NOT NULL ORDER BY id"
)
_NODES = text(
    "SELECT n.id, n.pool_id, n.hostname, n.state::text AS state, n.cordoned, n.simulated, n.labels,"
    " n.network, n.agent_version, n.cpu_total_millis, n.cpu_allocatable_millis, n.cpu_allocated_millis,"
    " n.mem_total_bytes, n.mem_allocatable_bytes, n.mem_allocated_bytes, n.mem_available_bytes,"
    " n.disk_free_bytes, n.last_heartbeat_at,"
    " CAST(extract(epoch FROM now() - n.last_heartbeat_at) AS double precision) AS heartbeat_age_seconds"
    " FROM nexus.nodes n WHERE (CAST(:after AS uuid) IS NULL OR n.id > :after)"
    " AND (CAST(:id AS uuid) IS NULL OR n.id = :id)"
    " AND (n.state::text = :state OR CAST(:state AS text) IS NULL AND (n.state <> 'REMOVED' OR n.id = :id))"
    " AND (CAST(:pool AS uuid) IS NULL OR n.pool_id = :pool)"
    " AND (CAST(:simulated AS boolean) IS NULL OR n.simulated = :simulated)"
    " AND (CAST(:model AS text) IS NULL OR EXISTS"
    " (SELECT FROM nexus.gpus g WHERE g.node_id = n.id AND g.model = :model))"
    " ORDER BY n.id LIMIT :limit"
)
# Nothing can be allocated before generation 2 brings the ledger.
_GPUS = text(
    "SELECT g.id, g.node_id, g.uuid, g.device_index AS index, g.model, g.architecture,"
    " g.mem_total_bytes AS memory_total_bytes, g.mem_used_bytes AS memory_used_bytes, g.utilization_pct,"
    " g.temperature_c, g.power_watts, g.health::text AS health, g.sampled_at, n.simulated, false AS allocated"
    " FROM nexus.gpus g JOIN nexus.nodes n ON n.id = g.node_id"
    " WHERE (CAST(:after AS uuid) IS NULL OR g.id > :after) AND (CAST(:id AS uuid) IS NULL OR g.id = :id)"
    " AND (n.state <> 'REMOVED' OR g.id = :id OR g.node_id = ANY(CAST(:nodes AS uuid[])))"
    " AND (CAST(:nodes AS uuid[]) IS NULL OR g.node_id = ANY(CAST(:nodes AS uuid[])))"
    " AND (CAST(:model AS text) IS NULL OR g.model = :model)"
    " AND (CAST(:health AS text) IS NULL OR g.health::text = :health)"
    " AND (CAST(:allocated AS boolean) IS NULL OR NOT :allocated)"
    " ORDER BY g.id LIMIT :limit"
)

# Jobs may use what is on READY nodes that are not cordoned. A lost node still has its last values, but nobody
# measures them now.
_TOTALS = text(
    "WITH n AS (SELECT *, state = 'READY' AND NOT cordoned AS usable FROM nexus.nodes"
    " WHERE state <> 'REMOVED'),"
    " c AS (SELECT count(*) AS nodes, count(*) FILTER (WHERE simulated) AS simulated,"
    " coalesce(sum(cpu_total_millis), 0) AS cpu, coalesce(sum(mem_total_bytes), 0) AS memory,"
    " coalesce(sum(cpu_allocatable_millis) FILTER (WHERE usable), 0) AS cpu_usable,"
    " coalesce(sum(mem_allocatable_bytes) FILTER (WHERE usable), 0) AS memory_usable,"
    " coalesce(sum(cpu_allocated_millis), 0) AS cpu_allocated,"
    " coalesce(sum(mem_allocated_bytes), 0) AS memory_allocated,"
    " sum(mem_available_bytes) FILTER (WHERE state <> 'LOST') AS memory_available FROM n),"
    " g AS (SELECT count(*) AS gpus,"
    " count(*) FILTER (WHERE n.usable AND g.health = 'HEALTHY') AS gpus_usable,"
    " count(g.utilization_pct) FILTER (WHERE n.state <> 'LOST') AS measured,"
    " CAST(avg(g.utilization_pct) FILTER (WHERE n.state <> 'LOST') AS double precision) AS utilization,"
    " sum(g.mem_used_bytes) FILTER (WHERE n.state <> 'LOST') AS memory_used"
    " FROM nexus.gpus g JOIN n ON n.id = g.node_id)"
    " SELECT c.*, g.*, now() AS as_of, coalesce((SELECT jsonb_object_agg(s.state, s.nodes) FROM"
    " (SELECT state::text AS state, count(*) AS nodes FROM n GROUP BY state) s), '{}') AS by_state FROM c, g"
).columns(by_state=JSONB)

# Nodes that an organization may use. Lost ones count for "later", because they can come back. The condition
# on the organization is needed too: the worker sees all. Nothing holds a GPU before generation 2 brings the
# ledger.
_MACHINES = text(
    "SELECT n.state = 'READY' AND NOT n.cordoned AS available, n.cpu_allocatable_millis AS cpu_millis,"
    " n.cpu_allocatable_millis - n.cpu_allocated_millis AS cpu_free, n.mem_allocatable_bytes AS memory_bytes,"
    " n.mem_allocatable_bytes - n.mem_allocated_bytes AS memory_free,"
    " coalesce((SELECT jsonb_agg(jsonb_build_array(g.model, g.mem_total_bytes, g.health = 'HEALTHY'))"
    " FROM nexus.gpus g WHERE g.node_id = n.id AND g.health <> 'MISSING'), '[]') AS gpus"
    " FROM nexus.nodes n WHERE n.state <> 'REMOVED' AND (n.org_id IS NULL OR n.org_id = :org)"
).columns(gpus=JSONB)

Found = Row[Any] | None


async def pools(tx: Transaction, limit: int, after: UUID | None) -> Sequence[Row[Any]]:
    return (await tx.connection.execute(_POOLS, {"limit": limit, "after": after})).all()


async def add_pool(tx: Transaction, data: NodePoolCreate) -> Row[Any]:
    row = {
        "org": data.dedicated_to_org,
        "name": data.name,
        "provider": data.provider,
        "template": json.dumps(data.node_template),
        "min": data.min_nodes,
        "max": data.max_nodes,
    }
    with unique_name():
        return (await tx.connection.execute(_ADD_POOL, row)).one()


async def organization_exists(tx: Transaction, org: UUID) -> bool:
    return (await tx.connection.execute(_ORGANIZATION, {"id": org})).scalar() is not None


async def lock_pool(tx: Transaction, pool: UUID) -> Found:
    return (await tx.connection.execute(_POOL, {"id": pool})).one_or_none()


async def add_token(tx: Transaction, pool: UUID, token_hash: bytes, by: UUID) -> Row[Any]:
    row = {"pool": pool, "hash": token_hash, "by": by, "life": TOKEN_LIFE}
    return (await tx.connection.execute(_ADD_TOKEN, row)).one()


async def lock_token(tx: Transaction, token_hash: bytes) -> Found:
    return (await tx.connection.execute(_TOKEN, {"hash": token_hash})).one_or_none()


async def token_used(tx: Transaction, token: UUID, node: UUID) -> None:
    await tx.connection.execute(_TOKEN_USED, {"id": token, "node": node})


async def lock_node(tx: Transaction, hostname: str) -> Found:
    return (await tx.connection.execute(_NODE_BY_NAME, {"hostname": hostname})).one_or_none()


async def count_nodes(tx: Transaction, pool: UUID) -> int:
    count: int = (await tx.connection.execute(_COUNT, {"pool": pool})).scalar_one()
    return count


async def add_node(tx: Transaction, pool: Row[Any], node: Inventory, version: str) -> UUID:
    row = {
        "pool": pool.id,
        "org": pool.org_id,
        "hostname": node.hostname,
        "k8s": node.kubernetes_node_name or None,
        "simulated": node.simulated,
        "labels": json.dumps(node.labels),
        "version": version,
        "cpu": node.cpu_total_millis,
        "cpu_free": node.cpu_allocatable_millis,
        "memory": node.memory_total_bytes,
        "memory_free": node.memory_allocatable_bytes,
        "disk": node.disk_total_bytes or None,
        "network": json.dumps([n.model_dump(exclude_none=True) for n in node.networks]),
    }
    with unique_name():
        created: UUID = (await tx.connection.execute(_ADD_NODE, row)).scalar_one()
        return created


async def first_certificate(tx: Transaction, node: UUID, issued: Issued) -> None:
    row = {"id": node, "serial": issued.serial, "end": issued.not_after}
    await tx.connection.execute(_FIRST_CERTIFICATE, row)


async def next_certificate(tx: Transaction, node: UUID, used: str, issued: Issued) -> bool:
    row = {"id": node, "used": used, "serial": issued.serial, "end": issued.not_after}
    return (await tx.connection.execute(_NEXT_CERTIFICATE, row)).scalar() is not None


async def connected(
    tx: Transaction, node: UUID, used: str, version: str, session: UUID, connection: UUID
) -> Found:
    row = {"id": node, "used": used, "version": version, "session": session, "connection": connection}
    return (await tx.connection.execute(_CONNECTED, row)).one_or_none()


async def store_inventory(tx: Transaction, node: UUID, found: FullInventory) -> None:
    row = {
        "id": node,
        "version": found.version,
        "k8s": found.kubernetes_node_name or None,
        "cpu": found.cpu_total_millis,
        "cpu_free": found.cpu_allocatable_millis,
        "memory": found.memory_total_bytes,
        "memory_free": found.memory_allocatable_bytes,
        "disk": found.disk_total_bytes or None,
        "labels": json.dumps(found.labels),
        "network": json.dumps([n.model_dump(exclude_none=True) for n in found.networks]),
        "topology": json.dumps({"links": [link.model_dump() for link in found.links]}),
    }
    await tx.connection.execute(_INVENTORY, row)


async def lock_reporting(tx: Transaction, node: UUID) -> Found:
    return (await tx.connection.execute(_LOCK_NODE, {"id": node})).one_or_none()


async def stored_up_to(tx: Transaction, node: UUID, sequence: int) -> None:
    await tx.connection.execute(_STORED, {"id": node, "sequence": sequence})


async def heartbeat(tx: Transaction, node: UUID, beat: Heartbeat | None) -> None:
    """Without a new one, the node is at least alive."""
    if beat is None:
        await tx.connection.execute(_ALIVE, {"id": node})
        return
    row = {"id": node, "memory": beat.memory_available_bytes, "disk": beat.disk_free_bytes}
    await tx.connection.execute(_HEARTBEAT, row)


async def lock_gpus(tx: Transaction, node: UUID, uuids: Sequence[str]) -> Sequence[Row[Any]]:
    """Those of the node and all with these numbers, wherever they are."""
    return (await tx.connection.execute(_GPUS_OF, {"node": node, "uuids": list(uuids)})).all()


async def put_gpu(tx: Transaction, node: UUID, gpu: GpuReport, *, known: bool) -> None:
    row = {
        "node": node,
        "uuid": gpu.uuid,
        "index": gpu.index,
        "model": gpu.model,
        "architecture": gpu.architecture or None,
        "memory": gpu.memory_total_bytes,
        "driver": gpu.driver_version or None,
        "cuda": gpu.cuda_version or None,
    }
    await tx.connection.execute(_UPDATE_GPU if known else _ADD_GPU, row)


async def store_samples(tx: Transaction, node: UUID, samples: Sequence[Sample]) -> None:
    rows = [
        {
            "node": node,
            "uuid": sample.uuid,
            "memory": sample.memory_used_bytes,
            "utilization": sample.utilization_pct,
            "heat": sample.temperature_c,
            "power": sample.power_watts,
        }
        for sample in sorted(samples, key=lambda s: s.uuid)
    ]
    if rows:
        await tx.connection.execute(_SAMPLE, rows)


async def set_gpu_health(tx: Transaction, gpu: UUID, health: str) -> int:
    version: int = (await tx.connection.execute(_GPU_HEALTH, {"id": gpu, "health": health})).scalar_one()
    return version


async def set_state(
    tx: Transaction, node: UUID, before: str, after: str, heard: datetime | None = None
) -> int | None:
    """None if the node has changed in the meantime, or was heard since."""
    row = {"id": node, "from": before, "to": after, "heard": heard}
    version: int | None = (await tx.connection.execute(_STATE, row)).scalar()
    return version


async def watched(tx: Transaction) -> tuple[datetime, Sequence[Row[Any]]]:
    """The clock of the database, which also gave the heartbeats their time."""
    now: datetime = (await tx.connection.execute(_NOW)).scalar_one()
    return now, (await tx.connection.execute(_WATCHED)).all()


async def nodes(tx: Transaction, limit: int, after: UUID | None = None, **by: object) -> Sequence[Row[Any]]:
    row = {"id": None, "state": None, "pool": None, "model": None, "simulated": None} | by
    return (await tx.connection.execute(_NODES, row | {"limit": limit, "after": after})).all()


async def gpus(
    tx: Transaction, limit: int | None, after: UUID | None = None, **by: object
) -> Sequence[Row[Any]]:
    row = {"id": None, "nodes": None, "model": None, "health": None, "allocated": None} | by
    return (await tx.connection.execute(_GPUS, row | {"limit": limit, "after": after})).all()


async def totals(tx: Transaction) -> Row[Any]:
    return (await tx.connection.execute(_TOTALS)).one()


async def machines(tx: Transaction, org: UUID) -> Sequence[Row[Any]]:
    return (await tx.connection.execute(_MACHINES, {"org": org})).all()
