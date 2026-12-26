"""Use cases of node pools and node identities. The only part of this module that others may import."""

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Row

from nexus.platform.errors import InvalidState, NexusError, NotAuthenticated, NotFound, ValidationFailed
from nexus.platform.http import Client, Page, Principal
from nexus.platform.uow import Actor, Transaction, UnitOfWork
from nexus.resource import repository
from nexus.resource.certificates import CertificateAuthority, Issued, Peer, request_key
from nexus.resource.domain import (
    Fit,
    GpuHealth,
    GpuHealthChanged,
    Machine,
    Need,
    NodeRegistered,
    NodeState,
    NodeStateChanged,
    Watched,
    hash_token,
    judge_fit,
    judge_silence,
    new_token,
)
from nexus.resource.schemas import (
    Capacity,
    FullInventory,
    Gpu,
    GpuEvent,
    Heartbeat,
    Hello,
    Node,
    NodePoolCreate,
    Registration,
)

__all__ = ["Capacity", "Fit", "Hardware", "Link", "Liveness", "Need", "Nodes", "Pools", "Stored", "fit_of"]
log = logging.getLogger(__name__)
INTERRUPTION = timedelta(seconds=10)  # of the rounds of Liveness, which should be a second apart


class Pools:
    def __init__(self, api: UnitOfWork, system: UnitOfWork) -> None:
        self._api, self._system = api, system

    async def list(self, caller: Principal, page: Page) -> tuple[Sequence[Row[Any]], UUID | None]:
        """Shared pools and those of the own organization."""
        uow = self._system if caller.sees_all else self._api
        async with uow(caller.actor()) as tx:
            rows = await repository.pools(tx, page.limit + 1, page.after)
        return rows[: page.limit], rows[page.limit - 1].id if len(rows) > page.limit else None

    async def create(self, caller: Principal, data: NodePoolCreate, client: Client) -> Row[Any]:
        if data.min_nodes > data.max_nodes:
            raise ValidationFailed("min_nodes", "This is more than max_nodes")
        async with self._system(caller.actor(client)) as tx:
            org = data.dedicated_to_org
            if org and not await repository.organization_exists(tx, org):
                raise ValidationFailed("dedicated_to_org", "There is no such organization")
            made = await repository.add_pool(tx, data)
            tx.audit("node_pool.create", "node_pool", made.id, detail={"name": made.name})
            return made

    async def create_token(self, caller: Principal, pool: UUID, client: Client) -> tuple[str, Row[Any]]:
        token = new_token()
        async with self._system(caller.actor(client)) as tx:
            if await repository.lock_pool(tx, pool) is None:
                raise NotFound
            made = await repository.add_token(tx, pool, hash_token(token), caller.user_id)
            tx.audit("node.create_bootstrap", "node_pool", pool, detail={"id": str(made.id)})
            return token, made


async def fit_of(tx: Transaction, org: UUID, need: Need) -> tuple[Fit, list[tuple[str, str]]]:
    rows = await repository.machines(tx, org)
    machines = [
        Machine(**{**row._mapping, "gpus": tuple((model, memory, free) for model, memory, free in row.gpus)})
        for row in rows
    ]
    return judge_fit(need, machines)


class Hardware:
    """Nodes and their GPUs, as people see them. Shared nodes are visible to every organization."""

    def __init__(self, api: UnitOfWork, system: UnitOfWork) -> None:
        self._api, self._system = api, system

    def _uow(self, caller: Principal) -> UnitOfWork:
        return self._system if caller.sees_all else self._api

    async def nodes(self, caller: Principal, page: Page, **by: object) -> tuple[list[Node], UUID | None]:
        async with self._uow(caller)(caller.actor()) as tx:
            rows = await repository.nodes(tx, page.limit + 1, page.after, **by)
            shown = rows[: page.limit]
            found = await repository.gpus(tx, None, nodes=[row.id for row in shown])
        gpus: dict[UUID, list[Gpu]] = {row.id: [] for row in shown}
        for gpu in found:
            gpus[gpu.node_id].append(_gpu(gpu))
        last = shown[-1].id if len(rows) > page.limit else None
        return [_node(row, sorted(gpus[row.id], key=lambda g: g.index)) for row in shown], last

    async def node(self, caller: Principal, node: UUID) -> Node:
        found, _ = await self.nodes(caller, Page(1, None), id=node)
        if not found:
            raise NotFound
        return found[0]

    async def gpus(self, caller: Principal, page: Page, **by: object) -> tuple[list[Gpu], UUID | None]:
        async with self._uow(caller)(caller.actor()) as tx:
            rows = await repository.gpus(tx, page.limit + 1, page.after, **by)
        shown = [_gpu(row) for row in rows[: page.limit]]
        return shown, shown[-1].id if len(rows) > page.limit else None

    async def gpu(self, caller: Principal, gpu: UUID) -> Gpu:
        found, _ = await self.gpus(caller, Page(1, None), id=gpu)
        if not found:
            raise NotFound
        return found[0]

    async def totals(self, caller: Principal) -> dict[str, Any]:
        """All nodes the caller can see, as one."""
        async with self._uow(caller)(caller.actor()) as tx:
            row = await repository.totals(tx)
        return {
            "nodes_by_state": row.by_state,
            "cpu_millis": Capacity(total=row.cpu, allocatable=row.cpu_usable, allocated=row.cpu_allocated),
            "memory_bytes": Capacity(
                total=row.memory,
                allocatable=row.memory_usable,
                allocated=row.memory_allocated,
                available=row.memory_available,
            ),
            # Nothing can be allocated before generation 2 brings the ledger.
            "gpus": Capacity(total=row.gpus, allocatable=row.gpus_usable, allocated=0),
            "gpus_measured": row.measured,
            "gpu_utilization_pct": row.utilization,
            "gpu_memory_used_bytes": row.memory_used,
            "simulated_share": row.simulated / row.nodes if row.nodes else 0,
            "as_of": row.as_of,
        }


def _gpu(row: Row[Any]) -> Gpu:
    return Gpu.model_validate(dict(row._mapping))  # row.index is a method of tuples


def _node(row: Row[Any], gpus: list[Gpu]) -> Node:
    return Node(
        **{name: getattr(row, name) for name in Node.model_fields if hasattr(row, name)},
        gpus=gpus,
        cpu_millis=Capacity(
            total=row.cpu_total_millis,
            allocatable=row.cpu_allocatable_millis,
            allocated=row.cpu_allocated_millis,
        ),
        memory_bytes=Capacity(
            total=row.mem_total_bytes,
            allocatable=row.mem_allocatable_bytes,
            allocated=row.mem_allocated_bytes,
            available=row.mem_available_bytes,
        ),
    )


Body = FullInventory | Heartbeat | GpuEvent


@dataclass(frozen=True, slots=True)
class Link:
    """One control stream of a node. A newer one replaces it."""

    node: UUID
    id: UUID


@dataclass(frozen=True, slots=True)
class Stored:
    up_to: int
    inventory_wanted: bool = False


class Nodes:
    """What agents ask for. A node belongs to no caller, so this runs with the system role."""

    def __init__(self, system: UnitOfWork, authority: CertificateAuthority) -> None:
        self._system, self._authority = system, authority

    async def register(self, data: Registration, address: str | None) -> tuple[UUID, Issued]:
        """Exchanges a token for an identity. If anything fails, the token stays unused."""
        actor = Actor("AGENT", data.inventory.hostname, source_ip=address)
        try:
            async with self._system(actor) as tx:
                return await self._register(tx, data)
        except NexusError as error:
            await self._refused(actor, "node.register", error)
            raise

    async def _register(self, tx: Transaction, data: Registration) -> tuple[UUID, Issued]:
        token = await repository.lock_token(tx, hash_token(data.bootstrap_token))
        if token is None:
            raise NotAuthenticated("The bootstrap token is not valid: used, too old or unknown")
        try:
            key = request_key(data.certificate_signing_request)
        except ValueError as error:
            raise ValidationFailed("certificate_signing_request", str(error)) from None
        pool, node = await repository.lock_pool(tx, token.pool_id), data.inventory
        if pool is None:
            raise NotFound
        if node.simulated != (pool.provider == "SIMULATED"):
            raise ValidationFailed("simulated", "Simulated nodes need a simulated pool, real ones another")
        known = await repository.lock_node(tx, node.hostname)
        if known is None:
            if await repository.count_nodes(tx, pool.id) >= pool.max_nodes:
                raise InvalidState(f"The pool has its {pool.max_nodes} nodes already")
            node_id = await repository.add_node(tx, pool, node, data.agent_version)
            event = NodeRegistered(
                pool_id=pool.id,
                hostname=node.hostname,
                simulated=node.simulated,
                cpu_total_millis=node.cpu_total_millis,
                memory_total_bytes=node.memory_total_bytes,
            )
            tx.emit(event, entity_id=node_id, entity_version=1)
        elif known.active or known.pool_id != pool.id:
            # Otherwise a token would be enough to take over a node that is at work.
            raise InvalidState("A node with this host name is active, or belongs to another pool")
        else:  # it was away for longer than its certificate, or never received it
            node_id = known.id
        issued = self._authority.node(node_id, key)
        await repository.first_certificate(tx, node_id, issued)
        await repository.token_used(tx, token.id, node_id)
        tx.audit(
            "node.register", "node", node_id, detail={"serial": issued.serial, "again": known is not None}
        )
        return node_id, issued

    async def renew(self, peer: Peer, request: bytes, address: str | None) -> Issued:
        actor = _agent(peer, address)
        try:
            key = request_key(request)
        except ValueError as error:
            raise ValidationFailed("certificate_signing_request", str(error)) from None
        issued = self._authority.node(peer.node_id, key)
        try:
            async with self._system(actor) as tx:
                if not await repository.next_certificate(tx, peer.node_id, peer.serial, issued):
                    raise NotAuthenticated("This certificate was replaced or the node was removed")
                tx.audit("node.renew_certificate", "node", peer.node_id, detail={"serial": issued.serial})
        except NotAuthenticated as error:
            await self._refused(actor, "node.renew_certificate", error)
            raise
        return issued

    async def connect(self, peer: Peer, hello: Hello, address: str | None) -> Link:
        """From now on only this stream may report for the node."""
        actor, link = _agent(peer, address), Link(peer.node_id, uuid4())

        async def work(tx: Transaction) -> None:
            row = await repository.connected(
                tx, link.node, peer.serial, hello.agent_version, hello.session_id, link.id
            )
            if row is None:
                raise NotAuthenticated("This certificate was replaced or the node was removed")
            if row.simulated != hello.inventory.simulated:
                raise ValidationFailed("inventory.simulated", "A node stays simulated or real")
            if row.hostname != hello.inventory.hostname:
                names = {"registered": row.hostname, "reported": hello.inventory.hostname}
                log.warning("a node reports another name and keeps the registered one", extra=names)
            await self._inventory(tx, link.node, hello.inventory)

        try:
            await self._system.run(actor, work)
        except NotAuthenticated as error:
            await self._refused(actor, "node.connect", error)
            raise
        return link

    async def store(self, link: Link, reports: Sequence[tuple[int, Body | None]]) -> Stored:
        """Everything or nothing. What is stored already does no harm when it comes again."""

        async def work(tx: Transaction) -> Stored:
            node = await repository.lock_reporting(tx, link.node)
            if node is None or node.state == "REMOVED":
                raise NotAuthenticated("The node was removed")
            if node.agent_connection != link.id:
                raise InvalidState("A newer connection of this node has replaced this one")
            fresh = [(number, body) for number, body in reports if not 0 < number <= node.agent_sequence]
            beats = [body for _, body in fresh if isinstance(body, Heartbeat)]
            version = node.inventory_version
            for _, body in fresh:
                if isinstance(body, FullInventory):
                    await self._inventory(tx, link.node, body)
                    version = body.version
                elif isinstance(body, GpuEvent):
                    await self._health(tx, link.node, {body.uuid: (body.health, body.reason)})
                elif body is not None and body is beats[-1]:  # the older ones say nothing more
                    await self._heartbeat(tx, node, body, version)
            if not beats:
                await repository.heartbeat(tx, link.node, None)
            up_to = max([node.agent_sequence, *(number for number, _ in reports)])
            if up_to > node.agent_sequence:
                await repository.stored_up_to(tx, link.node, up_to)
            return Stored(up_to, bool(beats) and beats[-1].inventory_version > version)

        return await self._system.run(Actor("AGENT", str(link.node)), work)

    async def _heartbeat(self, tx: Transaction, node: Row[Any], beat: Heartbeat, version: int) -> None:
        await repository.heartbeat(tx, node.id, beat)
        await repository.store_samples(tx, node.id, beat.gpus)
        await self._health(tx, node.id, {sample.uuid: (sample.health, "") for sample in beat.gpus})
        # Ready only with a known inventory and without containers that nobody expects (LLD, section 8).
        known = 0 < beat.inventory_version == version
        if node.state in ("REGISTERING", "SUSPECT", "LOST") and known and beat.containers_reconciled:
            await _change_state(tx, node.id, node.state, "READY")

    async def _health(self, tx: Transaction, node: UUID, found: Mapping[str, tuple[GpuHealth, str]]) -> None:
        if not found:
            return
        for gpu in await repository.lock_gpus(tx, node, []):
            health, reason = found.get(gpu.uuid, (gpu.health, ""))
            if health != gpu.health:
                await _change_health(tx, node, gpu, health, reason)

    async def _inventory(self, tx: Transaction, node: UUID, found: FullInventory) -> None:
        await repository.store_inventory(tx, node, found)
        usable = {gpu.uuid: gpu for gpu in found.gpus if gpu.memory_total_bytes}
        if len(usable) < len(found.gpus):
            log.warning("a GPU without a memory size is left out", extra={"node": str(node)})
        known = {gpu.uuid: gpu for gpu in await repository.lock_gpus(tx, node, list(usable))}
        for uuid, gpu in sorted(usable.items()):
            row = known.get(uuid)
            if row and row.node_id != node and row.health != "MISSING" and row.node_state not in _GONE:
                # Otherwise a node could take the GPUs of another one by naming their numbers.
                log.error("a GPU belongs to another node", extra={"gpu": uuid, "node": str(node)})
                tx.audit("gpu.claim", "gpu", row.id, outcome="DENIED", detail={"node": str(node)})
                continue
            await repository.put_gpu(tx, node, gpu, known=row is not None)
        for uuid, row in known.items():
            if row.node_id == node and uuid not in usable and row.health != "MISSING":
                await _change_health(tx, node, row, "MISSING", "not in the inventory of the node")

    async def _refused(self, actor: Actor, action: str, error: NexusError) -> None:
        async with self._system(actor) as tx:
            detail = {"code": error.code, "reason": error.detail}
            tx.audit(action, "node", None, outcome="DENIED", detail=detail)


def _agent(peer: Peer, address: str | None) -> Actor:
    return Actor("AGENT", str(peer.node_id), source_ip=address)


_GONE = ("LOST", "REMOVED")


async def _change_state(
    tx: Transaction, node: UUID, before: NodeState, after: NodeState, heard: datetime | None = None
) -> bool:
    version = await repository.set_state(tx, node, before, after, heard)
    if version is not None:
        event = NodeStateChanged(from_state=before, to_state=after)
        tx.emit(event, entity_id=node, entity_version=version)
        log.info("node state", extra={"node": str(node), "from": before, "to": after})
    return version is not None


async def _change_health(tx: Transaction, node: UUID, gpu: Row[Any], health: GpuHealth, reason: str) -> None:
    version = await repository.set_gpu_health(tx, gpu.id, health)
    event = GpuHealthChanged(
        node_id=node, uuid=gpu.uuid, from_health=gpu.health, to_health=health, reason=reason
    )
    tx.emit(event, entity_id=gpu.id, entity_version=version, key=node)


class Liveness:
    """Notices nodes that fall silent. Runs in the worker process, every second."""

    def __init__(self, system: UnitOfWork, suspect: timedelta, lost: timedelta) -> None:
        self._system, self._suspect, self._lost = system, suspect, lost
        self._since = self._last = datetime.min.replace(tzinfo=UTC)
        self._held: set[UUID] = set()

    async def round(self) -> None:
        async with self._system(Actor("SYSTEM", "liveness")) as tx:
            now, rows = await repository.watched(tx)
            if now - self._last > INTERRUPTION:
                # This process, the database or the whole computer stood still. Perhaps nobody could store
                # heartbeats, so everyone gets the full time again.
                self._since = now
            nodes = [Watched(row.id, row.state, row.last_heartbeat_at) for row in rows]
            changes, held = judge_silence(nodes, now, self._since, self._suspect, self._lost)
            if self._held and not held:
                # Most are back. The others may still be on their way, so they get the full time again.
                self._since = now
                changes, held = judge_silence(nodes, now, now, self._suspect, self._lost)
            for node, state in changes:
                await _change_state(tx, node.id, node.state, state, node.heard)
        self._last = now
        if held and not self._held:
            counts = {"silent": len(held), "nodes": len(nodes)}
            log.error("mass loss of heartbeats: no node becomes LOST until they are back", extra=counts)
        elif self._held and not held:
            log.warning("the mass loss of heartbeats has ended")
        self._held = held
