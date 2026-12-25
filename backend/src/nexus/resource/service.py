"""Use cases of node pools and node identities. The only part of this module that others may import."""

from collections.abc import Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import Row

from nexus.platform.errors import InvalidState, NexusError, NotAuthenticated, NotFound, ValidationFailed
from nexus.platform.http import Client, Page, Principal
from nexus.platform.uow import Actor, Transaction, UnitOfWork
from nexus.resource import repository
from nexus.resource.certificates import CertificateAuthority, Issued, Peer, request_key
from nexus.resource.domain import NodeRegistered, hash_token, new_token
from nexus.resource.schemas import NodePoolCreate, Registration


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

    async def connect(self, peer: Peer, version: str, address: str | None) -> None:
        actor = _agent(peer, address)
        async with self._system(actor) as tx:
            accepted = await repository.connected(tx, peer.node_id, peer.serial, version)
        if not accepted:
            error = NotAuthenticated("This certificate was replaced or the node was removed")
            await self._refused(actor, "node.connect", error)
            raise error

    async def _refused(self, actor: Actor, action: str, error: NexusError) -> None:
        async with self._system(actor) as tx:
            detail = {"code": error.code, "reason": error.detail}
            tx.audit(action, "node", None, outcome="DENIED", detail=detail)


def _agent(peer: Peer, address: str | None) -> Actor:
    return Actor("AGENT", str(peer.node_id), source_ip=address)
