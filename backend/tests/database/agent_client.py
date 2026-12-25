"""An agent for the tests: the fixtures of a real gRPC server, and the calls of its client."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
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

from nexus.gateway.agents import AgentServer
from nexus.platform import worker_pb2 as pb
from nexus.platform.ratelimit import RateLimiter
from nexus.platform.uow import UnitOfWork
from nexus.resource.certificates import CertificateAuthority, create_authority
from nexus.resource.domain import hash_token
from nexus.resource.service import Nodes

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


def inventory(hostname: str = "node-1", version: int = 1, **more: Any) -> pb.Inventory:
    values: dict[str, Any] = {"cpu_total_millis": 8000, "memory_total_bytes": 2**34} | more
    return pb.Inventory(hostname=hostname, version=version, **values)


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
        hello = pb.Hello(agent_version="1.0.0", protocol_version=1, inventory=inventory())
        async with self.channel(identity, self.server.port) as channel:
            method: Any = channel.stream_stream(
                "/nexus.worker.v1.AgentControl/Connect",
                request_serializer=pb.AgentMessage.SerializeToString,
                response_deserializer=pb.ControlMessage.FromString,
            )
            stream = method(timeout=15)
            await stream.write(first or pb.AgentMessage(session_id=str(uuid4()), hello=hello))
            greeting = await stream.read()
            while hold or greeting is grpc.aio.EOF:
                if await stream.read() is grpc.aio.EOF:
                    raise AssertionError("ended without an error")
            return greeting

    @asynccontextmanager
    async def stream(
        self, identity: Identity, found: Any, session: UUID | None = None
    ) -> AsyncIterator["Stream"]:
        """An open connection that has been greeted. `found` is the inventory in Hello."""
        async with self.channel(identity, self.server.port) as channel:
            method: Any = channel.stream_stream(
                "/nexus.worker.v1.AgentControl/Connect",
                request_serializer=pb.AgentMessage.SerializeToString,
                response_deserializer=pb.ControlMessage.FromString,
            )
            stream = Stream(method(timeout=60), str(session or uuid4()))
            await stream.send(hello=pb.Hello(agent_version="1.0.0", protocol_version=1, inventory=found))
            assert (await stream.read()).HasField("hello_ack")
            yield stream


class Stream:
    def __init__(self, call: Any, session: str) -> None:
        self.call, self.session = call, session

    async def send(self, sequence: int = 0, **body: Any) -> None:
        await self.call.write(pb.AgentMessage(sequence=sequence, session_id=self.session, **body))

    async def read(self) -> Any:
        async with asyncio.timeout(10):
            answer = await self.call.read()
        assert answer is not grpc.aio.EOF
        return answer

    async def stored(self, sequence: int, **body: Any) -> None:
        """Sends a report and waits until it is confirmed, which is after it is in the database."""
        await self.send(sequence, **body)
        assert (await self.read()).ack.up_to_sequence == sequence


@pytest.fixture
def agent(server: AgentServer, authority: CertificateAuthority) -> Agent:
    return Agent(server, authority)


async def refusal(work: Awaitable[Any]) -> tuple[Any, str]:
    with pytest.raises(grpc.aio.AioRpcError) as caught:
        await work
    return caught.value.code(), caught.value.details() or ""
