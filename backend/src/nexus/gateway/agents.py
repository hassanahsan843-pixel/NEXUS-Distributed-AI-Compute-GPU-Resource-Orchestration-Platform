"""gRPC server for the agents of the nodes (docs/api/worker.proto).

Two ports, because gRPC for Python can only demand a client certificate or not ask for it: one for the first
contact with a bootstrap token, one with mutual TLS. Which node speaks comes from the certificate alone.
"""

import asyncio
import logging
import secrets
import time
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable, Sequence
from contextlib import aclosing
from datetime import UTC, datetime
from itertools import count
from typing import Any
from urllib.parse import unquote

import grpc
from google.protobuf.json_format import MessageToDict
from pydantic import BaseModel, ValidationError
from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeout

from nexus.platform import worker_pb2 as pb
from nexus.platform.errors import InvalidState, NexusError, NotAuthenticated, ValidationFailed
from nexus.platform.logging import log_context
from nexus.platform.ratelimit import Limit, RateLimiter
from nexus.resource.certificates import SERVER_LIFE, CertificateAuthority, Peer, peer_of
from nexus.resource.schemas import FullInventory, GpuEvent, Heartbeat, Hello, Registration
from nexus.resource.service import Body, Nodes

log = logging.getLogger("nexus.agents")
PROTOCOL = 1
REGISTRATIONS = Limit("agent-registration", 60, alone=20)  # per address: many nodes can share one
RENEWALS = Limit("agent-renewal", 10)  # per node
CONNECTIONS = Limit("agent-connection", 60)  # per node
FIRST_MESSAGE_SECONDS = 10
MOST_WAITING = 500  # messages of one node; also the most that one transaction stores
LARGEST = 1024 * 1024
OPTIONS = [
    ("grpc.max_receive_message_length", LARGEST),
    ("grpc.so_reuseport", 0),  # a second process on this port is an error, not a silent split
    ("grpc.keepalive_time_ms", 30_000),  # notices a vanished node, and keeps NAT entries alive
    ("grpc.keepalive_timeout_ms", 10_000),
    ("grpc.http2.min_ping_interval_without_data_ms", 10_000),
]
_CODES = {
    400: grpc.StatusCode.INVALID_ARGUMENT,
    401: grpc.StatusCode.UNAUTHENTICATED,
    403: grpc.StatusCode.PERMISSION_DENIED,
    404: grpc.StatusCode.NOT_FOUND,
    409: grpc.StatusCode.FAILED_PRECONDITION,
    422: grpc.StatusCode.INVALID_ARGUMENT,
    429: grpc.StatusCode.RESOURCE_EXHAUSTED,
}
_REPORTS: dict[str, type[Body]] = {"inventory": FullInventory, "heartbeat": Heartbeat, "gpu_event": GpuEvent}
Context = grpc.aio.ServicerContext[Any, Any]


def _address(context: Context) -> str:
    """From "ipv4:10.0.0.1:5000" or "ipv6:%5B::1%5D:5000"."""
    return unquote(context.peer()).partition(":")[2].rpartition(":")[0].strip("[]")


def _peer(context: Context) -> Peer:
    for certificate in context.auth_context().get("x509_pem_cert", ()):
        if peer := peer_of(certificate):
            return peer
    raise NotAuthenticated("This needs the certificate of a node")


def _parse[M: BaseModel](form: type[M], message: Any, **more: object) -> M:
    try:
        return form.model_validate(MessageToDict(message, preserving_proto_field_name=True) | more)
    except ValidationError as error:
        first = error.errors(include_input=False, include_url=False, include_context=False)[0]
        field = ".".join(map(str, first["loc"])) or "message"
        raise ValidationFailed(field, first["msg"].removeprefix("Value error, ")) from None


def _database_away(error: Exception) -> bool:
    if isinstance(error, DBAPIError):
        return error.connection_invalidated or isinstance(error, InterfaceError | OperationalError)
    return isinstance(error, OSError | PoolTimeout)


def _refusal(error: Exception) -> tuple[grpc.StatusCode, str]:
    """Code and text for the agent. Unknown errors go to the log and show nothing."""
    if isinstance(error, NexusError) and error.status in _CODES:
        fields = "; ".join(f"{e.field}: {e.message}" for e in error.errors)
        return _CODES[error.status], f"{error.code}: {fields or error.detail or error.title}"
    if _database_away(error):  # the agents keep their reports and come again
        log.warning("the database does not answer", extra={"reason": type(error).__name__})
        return grpc.StatusCode.UNAVAILABLE, "DEPENDENCY_UNAVAILABLE"
    log.error("unhandled error", exc_info=error)
    return grpc.StatusCode.INTERNAL, "INTERNAL_ERROR"


class AgentServer:
    def __init__(
        self,
        nodes: Nodes,
        authority: CertificateAuthority,
        limiter: RateLimiter,
        names: Sequence[str],
        host: str,
        port: int,
        bootstrap_port: int,
    ) -> None:
        self._nodes, self._limiter = nodes, limiter
        self._authority, self._names = authority, names
        self._server = grpc.aio.server(options=OPTIONS, maximum_concurrent_rpcs=2000)
        self._server.add_generic_rpc_handlers(
            [
                grpc.method_handlers_generic_handler(
                    "nexus.worker.v1.AgentBootstrap",
                    {"Register": _unary(self._register, pb.RegisterRequest, pb.RegisterResponse)},
                ),
                grpc.method_handlers_generic_handler(
                    "nexus.worker.v1.AgentControl",
                    {
                        "Connect": _stream(self._connect, pb.AgentMessage, pb.ControlMessage),
                        "RenewCertificate": _unary(
                            self._renew, pb.RenewCertificateRequest, pb.RenewCertificateResponse
                        ),
                    },
                ),
            ]
        )
        address = f"[{host}]" if ":" in host else host
        self.port = self._server.add_secure_port(f"{address}:{port}", self._credentials(mutual=True))
        self.bootstrap_port = self._server.add_secure_port(
            f"{address}:{bootstrap_port}", self._credentials(mutual=False)
        )

    def _credentials(self, *, mutual: bool) -> grpc.ServerCredentials:
        """The own certificate is renewed while the process runs: gRPC asks at each new connection."""

        def configuration() -> tuple[grpc.ServerCertificateConfiguration, datetime]:
            key, issued = self._authority.server(self._names)
            trusted = self._authority.bundle if mutual else None
            made = grpc.ssl_server_certificate_configuration([(key, issued.chain)], trusted)
            return made, issued.not_after - SERVER_LIFE / 3

        first, renew_at = configuration()

        def current() -> grpc.ServerCertificateConfiguration | None:
            nonlocal renew_at
            if datetime.now(UTC) < renew_at:
                return None
            fresh, renew_at = configuration()
            return fresh

        return grpc.dynamic_ssl_server_credentials(
            first,
            current,  # type: ignore[arg-type]  # the stubs forget that None means "no change"
            require_client_authentication=mutual,
        )

    async def start(self) -> None:
        await self._server.start()
        log.info("agent server started", extra={"port": self.port, "bootstrap_port": self.bootstrap_port})

    async def stop(self, seconds: float = 2) -> None:
        """The streams of agents never end by themselves. They are cut off, and the agents connect again."""
        await self._server.stop(seconds)

    # ---- methods
    async def _register(self, request: Any, context: Context) -> Any:
        address = _address(context)
        await self._limiter.check(REGISTRATIONS, address)
        data = _parse(Registration, request, certificate_signing_request=request.certificate_signing_request)
        node, issued = await self._nodes.register(data, address)
        return pb.RegisterResponse(
            node_id=str(node), certificate_chain=issued.chain, not_after=issued.not_after
        )

    async def _renew(self, request: Any, context: Context) -> Any:
        peer = _peer(context)
        await self._limiter.check(RENEWALS, str(peer.node_id))
        issued = await self._nodes.renew(peer, request.certificate_signing_request, _address(context))
        return pb.RenewCertificateResponse(certificate_chain=issued.chain, not_after=issued.not_after)

    async def _connect(self, messages: AsyncIterator[Any], context: Context) -> AsyncGenerator[Any]:
        """Greets the agent, stores what it reports and confirms what is stored."""
        peer = _peer(context)
        await self._limiter.check(CONNECTIONS, str(peer.node_id))
        try:
            async with asyncio.timeout(FIRST_MESSAGE_SECONDS):
                first = await anext(messages, None)
        except TimeoutError:
            first = None
        if first is None or first.WhichOneof("body") != "hello":
            raise InvalidState("The first message must be Hello")
        if first.hello.protocol_version != PROTOCOL:
            raise InvalidState(f"This server speaks protocol version {PROTOCOL}")
        hello = _parse(Hello, first.hello, session_id=first.session_id)
        link = await self._nodes.connect(peer, hello, _address(context))
        settings = pb.Settings(gpu_temperature_limit_c=90)
        settings.heartbeat_interval.FromSeconds(5)
        settings.sample_interval.FromSeconds(5)
        numbers = count(1)
        yield pb.ControlMessage(sequence=next(numbers), hello_ack=pb.HelloAck(settings=settings))
        # If this process is too slow, the queue is full, and gRPC slows the agent down.
        inbox: asyncio.Queue[Any] = asyncio.Queue(MOST_WAITING)

        async def receive() -> None:
            try:
                async for message in messages:
                    await inbox.put(message)
            except Exception:
                log.info("the stream of an agent has broken", exc_info=True)
            await inbox.put(None)

        receiving = asyncio.create_task(receive())
        # TLS checks a certificate only at the start of a connection.
        left = (peer.not_after - datetime.now(UTC)).total_seconds()
        confirmed, asked = 0, False
        try:
            async with asyncio.timeout(left) as life:
                while (message := await inbox.get()) is not None:
                    batch = [message]
                    while not inbox.empty() and batch[-1] is not None:
                        batch.append(inbox.get_nowait())
                    ended = batch[-1] is None
                    reports = [(m.sequence, _report(m)) for m in batch if m is not None]
                    stored = await self._nodes.store(link, reports)
                    if stored.up_to > confirmed:
                        confirmed = stored.up_to
                        ack = pb.Ack(up_to_sequence=confirmed)
                        yield pb.ControlMessage(sequence=next(numbers), ack=ack)
                    if stored.inventory_wanted and not asked:
                        ask = pb.RequestInventory()
                        yield pb.ControlMessage(sequence=next(numbers), request_inventory=ask)
                    asked = stored.inventory_wanted
                    if ended:
                        break
        except TimeoutError:
            if not life.expired():  # the database took too long
                raise
            raise NotAuthenticated("The certificate has expired") from None
        finally:
            receiving.cancel()


def _report(message: Any) -> Body | None:
    """None: nothing to store. An unusable report is confirmed too: sent again, it would be no better."""
    kind = message.WhichOneof("body")
    if kind not in _REPORTS:  # containers and commands follow in G3-T04
        return None
    try:
        return _parse(_REPORTS[kind], getattr(message, kind))
    except ValidationFailed as error:
        problem = {"kind": kind, "field": error.errors[0].field, "problem": error.errors[0].message}
        log.warning("a report of an agent is not usable", extra=problem)
        return None


def _logged(address: str, started: float, code: grpc.StatusCode, method: str) -> None:
    extra = {
        "method": method,
        "status": code.name,
        "address": address,
        "duration_ms": round((time.perf_counter() - started) * 1000, 1),
    }
    log.info("agent request", extra=extra)


def _unary(work: Callable[[Any, Context], Awaitable[Any]], request: Any, response: Any) -> Any:
    async def handle(message: Any, context: Context) -> Any:
        address, started = _address(context), time.perf_counter()
        code, text, answer = grpc.StatusCode.OK, "", None
        with log_context(trace_id=secrets.token_hex(16)):
            try:
                answer = await work(message, context)
            except Exception as error:
                code, text = _refusal(error)
            _logged(address, started, code, work.__name__.strip("_"))
        if answer is None:
            await context.abort(code, text)
        return answer

    return grpc.unary_unary_rpc_method_handler(
        handle, request_deserializer=request.FromString, response_serializer=response.SerializeToString
    )


def _stream(
    work: Callable[[AsyncIterator[Any], Context], AsyncGenerator[Any]], request: Any, response: Any
) -> Any:
    async def handle(messages: AsyncIterator[Any], context: Context) -> AsyncIterator[Any]:
        # If the agent disappears during an answer, the rest of this runs when gRPC has freed the call.
        # To ask the context then ends the whole process with a segmentation fault.
        address, started = _address(context), time.perf_counter()
        code, text = grpc.StatusCode.OK, ""
        with log_context(trace_id=secrets.token_hex(16)):
            try:
                async with aclosing(work(messages, context)) as answers:
                    async for answer in answers:
                        yield answer
            except asyncio.CancelledError:  # the agent is gone, or this process stops
                code = grpc.StatusCode.CANCELLED
                raise
            except Exception as error:
                code, text = _refusal(error)
            finally:
                _logged(address, started, code, work.__name__.strip("_"))
        if code is not grpc.StatusCode.OK:
            await context.abort(code, text)

    return grpc.stream_stream_rpc_method_handler(
        handle, request_deserializer=request.FromString, response_serializer=response.SerializeToString
    )
