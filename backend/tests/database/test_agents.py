"""TC-INT-03 (registration) and TC-SEC-12: agents over real TLS, with PostgreSQL and Redis."""

import asyncio
import logging
import ssl
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import grpc
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine
from test_certificates import request

from nexus.gateway import agents
from nexus.gateway.agents import AgentServer
from nexus.platform import worker_pb2 as pb
from nexus.platform.housekeeping import housekeeping
from nexus.platform.ratelimit import RateLimiter
from nexus.platform.uow import UnitOfWork
from nexus.resource import certificates
from nexus.resource.certificates import CertificateAuthority, create_authority, peer_of
from nexus.resource.domain import hash_token
from nexus.resource.service import Nodes

from .conftest import A, B, Person

Code = grpc.StatusCode
NewToken = Callable[..., Awaitable[str]]


@pytest.fixture
def authority() -> CertificateAuthority:
    return CertificateAuthority(*create_authority())


@pytest.fixture
async def server(
    api_engine: AsyncEngine, worker_engine: AsyncEngine, redis: Redis, authority: CertificateAuthority
) -> AsyncIterator[AgentServer]:
    nodes = Nodes(UnitOfWork(worker_engine), authority)
    started = AgentServer(nodes, authority, RateLimiter(redis), ["localhost"], "127.0.0.1", 0, 0)
    await started.start()
    yield started
    await started.stop(0)


@pytest.fixture
def token(owner: asyncpg.Connection) -> NewToken:
    async def create(pool: str = "shared", provider: str = "MANUAL", most: int = 100, life: int = 60) -> str:
        value = f"nxb_{uuid4()}"
        await owner.execute(
            "INSERT INTO nexus.node_pools (name, provider, max_nodes) VALUES ($1, $2, $3) ON CONFLICT DO NOTHING",
            pool, provider, most,
        )  # fmt: skip
        await owner.execute(
            "INSERT INTO nexus.bootstrap_tokens (pool_id, token_hash, created_by, expires_at)"
            " SELECT p.id, $2, u.id, now() + make_interval(secs => $3) FROM nexus.node_pools p, nexus.users u"
            " WHERE p.name = $1 LIMIT 1",
            pool, hash_token(value), life,
        )  # fmt: skip
        return value

    return create


@dataclass(frozen=True)
class Identity:
    key: bytes
    chain: bytes


def private() -> tuple[ec.EllipticCurvePrivateKey, bytes]:
    key = ec.generate_private_key(ec.SECP256R1())
    return key, key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())


def issue(authority: CertificateAuthority, node: UUID) -> Identity:
    key, pem = private()
    return Identity(pem, authority.node(node, key.public_key()).chain)


class Agent:
    def __init__(self, server: AgentServer, authority: CertificateAuthority) -> None:
        self.server, self.trusted = server, authority.bundle

    def channel(self, identity: Identity | None, port: int) -> grpc.aio.Channel:
        login = (identity.key, identity.chain) if identity else (None, None)
        return grpc.aio.secure_channel(
            f"localhost:{port}", grpc.ssl_channel_credentials(self.trusted, *login)
        )

    async def call(
        self, service: str, message: Any, answer: Any, identity: Identity | None, port: int
    ) -> Any:
        async with self.channel(identity, port) as channel:
            method: Any = channel.unary_unary(
                f"/nexus.worker.v1.{service}",
                request_serializer=type(message).SerializeToString,
                response_deserializer=answer.FromString,
            )
            return await method(message, timeout=10)

    async def register(self, token: str, hostname: str = "node-1", **more: Any) -> tuple[UUID, Identity]:
        key, pem = private()
        values: dict[str, Any] = {
            "cpu_total_millis": 8000,
            "memory_total_bytes": 2**34,
            "labels": {"zone": "a"},
        } | more
        message = pb.RegisterRequest(
            bootstrap_token=token,
            certificate_signing_request=values.pop("csr", request(key)),
            agent_version=values.pop("agent_version", "1.0.0"),
            inventory=pb.Inventory(hostname=hostname, **values),
        )
        port = self.server.bootstrap_port
        answer = await self.call("AgentBootstrap/Register", message, pb.RegisterResponse, None, port)
        return UUID(answer.node_id), Identity(pem, answer.certificate_chain)

    async def renew(self, identity: Identity | None, port: int | None = None) -> Identity:
        key, pem = private()
        message = pb.RenewCertificateRequest(certificate_signing_request=request(key))
        answer = await self.call(
            "AgentControl/RenewCertificate",
            message,
            pb.RenewCertificateResponse,
            identity,
            port or self.server.port,
        )
        return Identity(pem, answer.certificate_chain)

    async def connect(self, identity: Identity, first: Any = None, hold: bool = False) -> Any:
        """Returns the greeting. With `hold` it waits until the server ends the stream."""
        hello = pb.Hello(agent_version="1.0.0", protocol_version=1)
        async with self.channel(identity, self.server.port) as channel:
            method: Any = channel.stream_stream(
                "/nexus.worker.v1.AgentControl/Connect",
                request_serializer=pb.AgentMessage.SerializeToString,
                response_deserializer=pb.ControlMessage.FromString,
            )
            stream = method(timeout=15)
            await stream.write(first or pb.AgentMessage(sequence=1, hello=hello))
            greeting = await stream.read()
            while hold or greeting is grpc.aio.EOF:
                if await stream.read() is grpc.aio.EOF:
                    raise AssertionError("ended without an error")
            return greeting


@pytest.fixture
def agent(server: AgentServer, authority: CertificateAuthority) -> Agent:
    return Agent(server, authority)


async def refusal(work: Awaitable[Any]) -> tuple[Any, str]:
    with pytest.raises(grpc.aio.AioRpcError) as caught:
        await work
    return caught.value.code(), caught.value.details() or ""


async def denied(owner: asyncpg.Connection, action: str) -> int:
    count: int = await owner.fetchval(
        "SELECT count(*) FROM nexus.audit_logs WHERE action = $1 AND outcome = 'DENIED' AND actor_type = 'AGENT'",
        action,
    )
    return count


async def test_a_token_gives_one_node_an_identity(
    agent: Agent, token: NewToken, owner: asyncpg.Connection, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    value = await token()
    node, identity = await agent.register(value, networks=[pb.NetworkInterface(name="eth0", speed_mbps=1000)])
    row = await owner.fetchrow(
        "SELECT *, state::text AS s, network::text AS n FROM nexus.nodes WHERE id = $1", node
    )
    assert row is not None
    assert (row["hostname"], row["s"], row["org_id"], row["cpu_total_millis"]) == (
        "node-1",
        "REGISTERING",
        None,
        8000,
    )
    assert '"speed_mbps": 1000' in row["n"]
    peer = peer_of(identity.chain)
    assert peer is not None
    assert (peer.node_id, peer.serial, peer.not_after) == (node, row["cert_serial"], row["cert_expires_at"])
    for again in ("node-1", "node-2"):
        code, text = await refusal(agent.register(value, again))
        assert (code, text.split(":")[0]) == (Code.UNAUTHENTICATED, "NOT_AUTHENTICATED")
    assert (await refusal(agent.register("nxb_unknown", "node-2")))[0] == Code.UNAUTHENTICATED
    assert (await refusal(agent.register(await token(life=-1), "node-2")))[0] == Code.UNAUTHENTICATED
    assert await owner.fetchval("SELECT count(*) FROM nexus.nodes WHERE org_id IS NULL") == 1
    assert await denied(owner, "node.register") == 4
    event = await owner.fetchrow("SELECT type, payload->>'entity_id' AS id FROM nexus.outbox_events")
    assert event is not None
    assert tuple(event) == ("node.registered.v1", str(node))
    assert value not in caplog.text
    stored = await owner.fetch("SELECT to_jsonb(t)::text FROM nexus.bootstrap_tokens t")
    stored += await owner.fetch("SELECT to_jsonb(t)::text FROM nexus.audit_logs t")
    assert value not in "".join(r[0] for r in stored)


async def test_a_token_used_ten_times_at_once_works_once(
    agent: Agent, token: NewToken, owner: asyncpg.Connection
) -> None:
    value = await token()
    results = await asyncio.gather(
        *(agent.register(value, f"n{i}") for i in range(10)), return_exceptions=True
    )
    assert sum(isinstance(r, tuple) for r in results) == 1
    assert await owner.fetchval("SELECT count(*) FROM nexus.nodes WHERE org_id IS NULL") == 1


async def test_wrong_requests_leave_the_token_unused(
    agent: Agent, token: NewToken, owner: asyncpg.Connection
) -> None:
    value = await token()
    for more in (
        {"hostname": ""},
        {"hostname": "a b"},
        {"cpu_total_millis": 0},
        {"memory_total_bytes": -1},
        {"cpu_allocatable_millis": 9000},
        {"csr": b"x"},
        {"agent_version": "x" * 50},
        {"simulated": True},
        {"labels": {"a": "\x00"}},
    ):
        code, text = await refusal(agent.register(value, **more))
        assert (code, text.split(":")[0]) == (Code.INVALID_ARGUMENT, "VALIDATION_FAILED"), more
    assert (await refusal(agent.register(value, csr=b"x" * 1_100_000)))[0] == Code.RESOURCE_EXHAUSTED
    assert await owner.fetchval("SELECT count(*) FROM nexus.nodes WHERE org_id IS NULL") == 0
    await agent.register(value)


async def test_a_pool_has_a_limit_and_a_kind(agent: Agent, token: NewToken) -> None:
    await agent.register(await token("small", most=1), "node-1")
    code, text = await refusal(agent.register(await token("small"), "node-2"))
    assert (code, "1 nodes already" in text) == (Code.FAILED_PRECONDITION, True)
    assert (await refusal(agent.register(await token("sim", "SIMULATED"), "s")))[0] == Code.INVALID_ARGUMENT
    await agent.register(await token("sim"), "s", simulated=True)


async def test_an_active_identity_cannot_be_taken_over(
    agent: Agent, token: NewToken, owner: asyncpg.Connection
) -> None:
    node, first = await agent.register(await token())
    # The answer was lost, so the node never connected: a new token gives it the same identity again.
    again, second = await agent.register(await token())
    assert again == node
    assert (await refusal(agent.connect(first)))[0] == Code.UNAUTHENTICATED
    await agent.connect(second)
    assert (await refusal(agent.register(await token())))[0] == Code.FAILED_PRECONDITION
    await agent.connect(second)  # still valid
    # Away for longer than its certificate: allowed, but only with a token of the same pool.
    await owner.execute("UPDATE nexus.nodes SET cert_expires_at = now() WHERE id = $1", node)
    assert (await refusal(agent.register(await token("other"))))[0] == Code.FAILED_PRECONDITION
    assert (await agent.register(await token()))[0] == node
    # A removed node starts anew.
    await owner.execute("UPDATE nexus.nodes SET state = 'REMOVED' WHERE id = $1", node)
    assert (await agent.register(await token()))[0] != node


async def test_only_a_valid_certificate_opens_the_control_port(
    agent: Agent,
    token: NewToken,
    owner: asyncpg.Connection,
    authority: CertificateAuthority,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    node, good = await agent.register(await token())
    assert (await agent.renew(good)).chain
    server_key, server_chain = authority.server(["localhost"])
    foreign = issue(CertificateAuthority(*create_authority()), node)
    with monkeypatch.context() as patch:
        patch.setattr(certificates, "NODE_LIFE", timedelta(seconds=-60))
        expired = issue(authority, node)
    for refused in (None, foreign, expired):  # by TLS
        assert (await refusal(agent.renew(refused)))[0] == Code.UNAVAILABLE
    # Signed by the CA, but for no node, for an unknown one, or never given to this node.
    for refused in (
        Identity(server_key, server_chain.chain),
        issue(authority, uuid4()),
        issue(authority, node),
    ):
        assert (await refusal(agent.renew(refused)))[0] in (Code.UNAUTHENTICATED, Code.UNAVAILABLE)
        assert (await refusal(agent.connect(refused)))[0] in (Code.UNAUTHENTICATED, Code.UNAVAILABLE)
    # The first port asks for no certificate, so nothing but the registration works there.
    for identity in (None, good):
        assert (await refusal(agent.renew(identity, agent.server.bootstrap_port)))[0] == Code.UNAUTHENTICATED
    assert await denied(owner, "node.renew_certificate") == 2
    assert await denied(owner, "node.connect") == 2


async def test_renewal_survives_a_lost_answer_and_ends_old_certificates(
    agent: Agent, token: NewToken, owner: asyncpg.Connection
) -> None:
    node, first = await agent.register(await token())
    lost = await agent.renew(first)
    second = await agent.renew(first)  # the answer above did not arrive
    assert (await refusal(agent.renew(lost)))[0] == Code.UNAUTHENTICATED
    await agent.connect(first)
    third = await agent.renew(second)
    assert (await refusal(agent.renew(first)))[0] == Code.UNAUTHENTICATED
    assert (await refusal(agent.connect(first)))[0] == Code.UNAUTHENTICATED
    await agent.connect(second)
    await agent.connect(third)
    peer = peer_of(third.chain)
    assert peer is not None
    row = await owner.fetchrow("SELECT cert_serial, cert_expires_at FROM nexus.nodes WHERE id = $1", node)
    assert row is not None
    assert (peer.node_id, tuple(row)) == (node, (peer.serial, peer.not_after))
    await owner.execute("UPDATE nexus.nodes SET state = 'REMOVED' WHERE id = $1", node)
    assert (await refusal(agent.renew(third)))[0] == Code.UNAUTHENTICATED
    assert (await refusal(agent.connect(third)))[0] == Code.UNAUTHENTICATED


async def test_the_stream_starts_with_hello(
    agent: Agent, token: NewToken, owner: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    node, identity = await agent.register(await token())
    for first in (
        pb.AgentMessage(sequence=1, heartbeat=pb.Heartbeat()),
        pb.AgentMessage(sequence=1, hello=pb.Hello(agent_version="1", protocol_version=2)),
    ):
        assert (await refusal(agent.connect(identity, first)))[0] == Code.FAILED_PRECONDITION
    assert await owner.fetchval("SELECT last_heartbeat_at FROM nexus.nodes WHERE id = $1", node) is None
    greeting = await agent.connect(identity)
    assert greeting.hello_ack.settings.heartbeat_interval.seconds == 5
    assert await owner.fetchval("SELECT last_heartbeat_at FROM nexus.nodes WHERE id = $1", node) is not None


async def test_the_stream_ends_with_the_certificate(
    agent: Agent, token: NewToken, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(certificates, "NODE_LIFE", timedelta(seconds=4))
    _, identity = await agent.register(await token())
    code, text = await refusal(agent.connect(identity, hold=True))
    assert (code, "expired" in text) == (Code.UNAUTHENTICATED, True)


async def test_a_node_cannot_pretend_to_be_the_control_plane(
    agent: Agent, authority: CertificateAuthority
) -> None:
    stolen = issue(authority, uuid4())
    fake = grpc.aio.server()
    port = fake.add_secure_port("127.0.0.1:0", grpc.ssl_server_credentials([(stolen.key, stolen.chain)]))
    await fake.start()
    code, _ = await refusal(agent.renew(None, port))
    await fake.stop(0)
    assert code == Code.UNAVAILABLE


async def test_the_own_certificate_is_replaced_while_running(
    server: AgentServer,
    worker_engine: AsyncEngine,
    redis: Redis,
    authority: CertificateAuthority,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def seen(port: int) -> str:
        return ssl.get_server_certificate(("127.0.0.1", port), timeout=5)

    async def twice(port: int) -> bool:
        return await asyncio.to_thread(seen, port) == await asyncio.to_thread(seen, port)

    assert await twice(server.bootstrap_port)
    monkeypatch.setattr(agents, "SERVER_LIFE", certificates.SERVER_LIFE * 4)  # so it is always due
    nodes = Nodes(UnitOfWork(worker_engine), authority)
    due = AgentServer(nodes, authority, RateLimiter(redis), ["localhost"], "127.0.0.1", 0, 0)
    await due.start()
    assert not await twice(due.bootstrap_port)
    await due.stop(0)


async def test_too_many_attempts_are_refused(agent: Agent, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agents, "REGISTRATIONS", replace(agents.REGISTRATIONS, per_minute=2))
    codes = [(await refusal(agent.register("nxb_x")))[0] for _ in range(3)]
    assert codes == [Code.UNAUTHENTICATED, Code.UNAUTHENTICATED, Code.RESOURCE_EXHAUSTED]


async def test_internal_errors_show_nothing(
    agent: Agent, token: NewToken, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def broken(*_: object) -> None:
        raise RuntimeError("inner secret")

    value = await token()
    monkeypatch.setattr(Nodes, "register", broken)
    assert await refusal(agent.register(value)) == (Code.INTERNAL, "INTERNAL_ERROR")
    assert "inner secret" in caplog.text


async def test_the_whole_way_from_the_api_to_the_node(
    person: Person, agent: Agent, owner: asyncpg.Connection, worker_engine: AsyncEngine
) -> None:
    root = await person("root@example.test", admin=True)
    admin = await person("admin@example.test", "ORG_ADMIN")
    pool = (await root.post("/node-pools", json={"name": "lab", "provider": "MANUAL"})).json()
    assert (pool["max_nodes"], pool["schedule"]) == (100, [])
    path = f"/node-pools/{pool['id']}/bootstrap-tokens"
    assert (await admin.post(path)).status_code == 403
    assert (await root.post(f"/node-pools/{uuid4()}/bootstrap-tokens")).status_code == 404
    made = await root.post(path)
    assert (made.status_code, made.headers["Cache-Control"]) == (201, "no-store")
    await agent.connect((await agent.register(made.json()["token"]))[1])
    assert (await root.post("/node-pools", json={"name": "lab", "provider": "MANUAL"})).status_code == 409
    for body in ({"min_nodes": 5, "max_nodes": 1}, {"dedicated_to_org": str(uuid4())}, {"max_nodes": -1}):
        assert (
            await root.post("/node-pools", json={"name": "x1", "provider": "MANUAL"} | body)
        ).status_code == 422
    for org in (A, B):
        body = {"name": f"only {org[-1]}", "provider": "MANUAL", "dedicated_to_org": org}
        assert (await root.post("/node-pools", json=body)).json()["dedicated_to_org"] == org
    names = {p["name"] for p in (await admin.get("/node-pools")).json()["items"]}
    assert (names >= {"lab", "only a"}, "only b" in names) == (True, False)
    assert {"only a", "only b"} <= {p["name"] for p in (await root.get("/node-pools")).json()["items"]}
    await owner.execute("UPDATE nexus.bootstrap_tokens SET expires_at = now() - interval '31 days'")
    await housekeeping(worker_engine)
    assert await owner.fetchval("SELECT count(*) FROM nexus.bootstrap_tokens") == 0
