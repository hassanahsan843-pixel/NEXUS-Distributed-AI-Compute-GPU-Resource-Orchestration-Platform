"""SQL of node pools and nodes. Only the list of pools can run with the role of the API."""

import json
from collections.abc import Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import Row, text

from nexus.platform.uow import Transaction, unique_name
from nexus.resource.certificates import Issued
from nexus.resource.domain import TOKEN_LIFE
from nexus.resource.schemas import Inventory, NodePoolCreate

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
_CONNECTED = text(
    "UPDATE nexus.nodes SET last_heartbeat_at = now(), agent_version = :version"
    " WHERE id = :id AND state <> 'REMOVED' AND :used IN (cert_serial, cert_previous_serial) RETURNING id"
)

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


async def connected(tx: Transaction, node: UUID, used: str, version: str) -> bool:
    row = {"id": node, "used": used, "version": version}
    return (await tx.connection.execute(_CONNECTED, row)).scalar() is not None
