"""The agent: observes the machine, and keeps one connection to the control plane (LLD section 8).

Observing never waits for the connection. What cannot be sent stays in the buffer.
"""

import asyncio
import logging
import random
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import grpc
import pynvml as nvml

from nexus_agent import __version__, host
from nexus_agent import worker_pb2 as pb
from nexus_agent.buffer import Buffer
from nexus_agent.config import Config
from nexus_agent.gpus import HEALTHY, UNHEALTHY, Gpus, Reading, Source
from nexus_agent.host import Machine
from nexus_agent.identity import Identity, Store, new_request

log = logging.getLogger(__name__)
PROTOCOL = 1
ANSWER_SECONDS = 10
GPU_SECONDS = 4  # shorter than a heartbeat interval: a driver that hangs must not look like a dead node
START_SECONDS = 60  # without persistence mode, a driver needs seconds for each GPU
INVENTORY_SECONDS = 60
RENEW_AGAIN_SECONDS = 60
STEADY_SECONDS = 30  # a connection that lasted this long was a good one
LONGEST_WAIT = 30
OPTIONS = [
    ("grpc.keepalive_time_ms", 15_000),
    ("grpc.keepalive_timeout_ms", 5_000),
    ("grpc.http2.max_pings_without_data", 0),
    ("grpc.max_receive_message_length", 2**20),
]
# Trying again with the same token or data cannot help. A person has to do something.
_FINAL = {
    grpc.StatusCode.UNAUTHENTICATED,
    grpc.StatusCode.PERMISSION_DENIED,
    grpc.StatusCode.NOT_FOUND,
    grpc.StatusCode.INVALID_ARGUMENT,
    grpc.StatusCode.FAILED_PRECONDITION,
}


class Refused(Exception):
    """The control plane does not accept this node. The process ends, so that this is noticed."""


@dataclass(frozen=True, slots=True)
class Lost:
    """How a connection ended."""

    code: str
    detail: str
    greeted: bool
    seconds: float


class Backoff:
    """Longer and longer, and random, so that not all agents come back in the same moment."""

    def __init__(self) -> None:
        self.failures = 0

    def next(self) -> float:
        longest = min(LONGEST_WAIT, 2**self.failures)
        self.failures = min(self.failures + 1, 10)
        return random.uniform(0, longest)  # noqa: S311  not a secret


class Agent:
    def __init__(
        self, config: Config, store: Store, machine: Machine = host, gpus: Source | None = None
    ) -> None:
        self._config, self._store, self._machine = config, store, machine
        self._gpus: Source = gpus or Gpus()
        self._session, self._buffer = str(uuid.uuid4()), Buffer(config.most_reports)
        self._inventory, self._inventory_wanted = pb.Inventory(), False
        self._settings = pb.Settings(gpu_temperature_limit_c=90)
        self._settings.heartbeat_interval.FromSeconds(5)
        self._settings.sample_interval.FromSeconds(5)
        self._readings: list[Reading] = []
        self._read_at = float("-inf")
        self._health: dict[str, pb.GpuHealth] = {}
        self._thread = ThreadPoolExecutor(1, "nvml")
        self._pending: asyncio.Future[Any] | None = None

    @property
    def stuck(self) -> bool:
        """The driver never answered. Its thread would keep the process alive."""
        return self._pending is not None and not self._pending.done()

    async def run(self) -> None:
        """Returns only through an exception: Refused, or cancellation."""
        self._machine.sample(self._config)  # starts the measurement of the CPU
        await self._discover(START_SECONDS)
        observing = asyncio.create_task(self._observe())
        controlling = asyncio.create_task(self._control())
        try:
            done, _ = await asyncio.wait({observing, controlling}, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            for task in (observing, controlling):
                task.cancel()
            await asyncio.gather(observing, controlling, return_exceptions=True)
            self._thread.shutdown(wait=False, cancel_futures=True)

    # ---- observing
    async def _observe(self) -> None:
        discovered = time.monotonic()
        while True:
            started = time.monotonic()
            if started - discovered >= INVENTORY_SECONDS:
                await self._discover(GPU_SECONDS)
                discovered = started
            await self._heartbeat()
            (self._config.state_dir / "alive").touch()
            interval = min(60.0, max(1.0, self._settings.heartbeat_interval.ToTimedelta().total_seconds()))
            await asyncio.sleep(max(0.1, started + interval - time.monotonic()))

    async def _driver(self, seconds: float, call: Callable[..., Any], *arguments: Any) -> Any:
        """In the thread for NVML. TimeoutError also while an earlier call still hangs."""
        if self.stuck:
            raise TimeoutError
        self._pending = asyncio.get_running_loop().run_in_executor(self._thread, call, *arguments)
        self._pending.add_done_callback(lambda f: f.cancelled() or f.exception())
        return await asyncio.wait_for(asyncio.shield(self._pending), seconds)

    async def _discover(self, seconds: float) -> None:
        """Takes over a changed inventory. If the driver fails, the GPUs known so far stay in it."""
        new = self._machine.inventory(self._config)
        try:
            gpus, links = await self._driver(seconds, self._gpus.discover)
        except (TimeoutError, nvml.NVMLError) as error:
            log.error("the GPUs cannot be read", extra={"reason": str(error) or "no answer"})
            gpus, links = self._inventory.gpus, self._inventory.links
        new.gpus.extend(gpus)
        new.links.extend(links)
        new.version = self._inventory.version
        if new == self._inventory:
            return
        # From the clock, so that a restarted agent does not use a number again for another content.
        new.version = max(self._inventory.version + 1, time.time_ns() // 1_000_000)
        for gpu in new.gpus:
            self._health.setdefault(gpu.uuid, HEALTHY)
        self._inventory = new
        self._buffer.changed.set()
        shown = {"gpus": [g.model for g in new.gpus], "cpus": new.cpu_total_millis // 1000}
        log.info("inventory", extra=shown | {"memory_bytes": new.memory_total_bytes, "version": new.version})

    async def _sample(self) -> None:
        """All GPUs this process has ever seen, so that one that disappears is reported and not forgotten."""
        known = list(self._health)
        try:
            limit = self._settings.gpu_temperature_limit_c
            self._readings = await self._driver(GPU_SECONDS, self._gpus.read, known, limit)
        except TimeoutError:
            silent = "the driver does not answer"
            self._readings = [Reading(pb.GpuSample(uuid=u, health=UNHEALTHY), silent) for u in known]
        for reading in self._readings:
            gpu = reading.sample
            if gpu.health == self._health[gpu.uuid]:
                continue
            self._health[gpu.uuid] = gpu.health
            name = pb.GpuHealth.Name(gpu.health).removeprefix("GPU_HEALTH_")
            log.warning("GPU health", extra={"gpu": gpu.uuid, "health": name, "reason": reading.reason})
            self._report(gpu_event=pb.GpuEvent(uuid=gpu.uuid, health=gpu.health, reason=reading.reason))

    async def _heartbeat(self) -> None:
        interval = self._settings.sample_interval.ToTimedelta().total_seconds()
        if self._health and time.monotonic() - self._read_at >= interval - 0.5:
            self._read_at = time.monotonic()
            await self._sample()
        now = self._machine.sample(self._config)
        self._report(
            heartbeat=pb.Heartbeat(
                inventory_version=self._inventory.version,
                memory_available_bytes=now.memory_available_bytes,
                disk_free_bytes=now.disk_free_bytes,
                cpu_utilization_pct=now.cpu_utilization_pct,
                gpus=[r.sample for r in self._readings],
                # No NEXUS container can run on a node before G3-T04, which compares them here.
                containers_reconciled=True,
            )
        )

    def _report(self, **body: Any) -> None:
        self._buffer.add(lambda sequence: self._message(sequence, **body))

    def _message(self, sequence: int = 0, **body: Any) -> pb.AgentMessage:
        message = pb.AgentMessage(sequence=sequence, session_id=self._session, **body)
        message.observed_at.FromDatetime(datetime.now(UTC))
        return message

    # ---- connection
    async def _control(self) -> None:
        identity, backoff = self._store.load(), Backoff()
        while True:
            if identity is None or identity.expired:
                identity = await self._register()
            connection = asyncio.create_task(self._connect(identity))
            try:
                renewed = await self._renew_when_due(identity, connection)
            finally:
                if not connection.done():
                    connection.cancel()
                    # Not suppress(CancelledError): that would also swallow a request to stop this task.
                    await asyncio.gather(connection, return_exceptions=True)
            if renewed:  # the server ends a stream together with the certificate it began with
                identity = renewed
                continue
            lost = connection.result()
            extra = {"code": lost.code, "reason": lost.detail, "seconds": round(lost.seconds, 1)}
            if lost.code == grpc.StatusCode.UNAUTHENTICATED.name and not lost.greeted:
                log.error("the control plane refuses this identity", extra=extra)
                identity = None
                continue
            if lost.greeted and lost.seconds >= STEADY_SECONDS:
                backoff.failures = 0
            wait = backoff.next()
            log.warning(
                "not connected", extra=extra | {"again_in": round(wait, 1), "waiting": len(self._buffer)}
            )
            await asyncio.sleep(wait)

    def _channel(self, address: str, identity: Identity | None) -> grpc.aio.Channel:
        # Read again each time: the file changes when the authority is replaced.
        trusted = self._config.ca_file.read_bytes() + (identity.authorities if identity else b"")
        login = (identity.key, identity.chain) if identity else (None, None)
        return grpc.aio.secure_channel(
            address, grpc.ssl_channel_credentials(trusted, *login), options=OPTIONS
        )

    async def _call(self, method: str, request: Any, answer: Any, identity: Identity | None) -> Any:
        address = self._config.control_address if identity else self._config.bootstrap_address
        async with self._channel(address, identity) as channel:
            call: Any = channel.unary_unary(
                f"/nexus.worker.v1.{method}",
                request_serializer=type(request).SerializeToString,
                response_deserializer=answer.FromString,
            )
            return await call(request, timeout=ANSWER_SECONDS)

    async def _register(self) -> Identity:
        """Repeats while the control plane is away. A refusal is final."""
        if not self._config.token:
            raise Refused(
                "This node has no valid certificate. Set NEXUS_AGENT_BOOTSTRAP_TOKEN to a new token"
            )
        backoff = Backoff()
        while True:
            key, csr = new_request()
            request = pb.RegisterRequest(
                bootstrap_token=self._config.token,
                certificate_signing_request=csr,
                inventory=self._inventory,
                agent_version=__version__,
            )
            try:
                answer = await self._call("AgentBootstrap/Register", request, pb.RegisterResponse, None)
            except grpc.aio.AioRpcError as error:
                if error.code() in _FINAL:
                    raise Refused(f"The registration was refused. {error.details()}") from None
                wait = backoff.next()
                extra = {"code": error.code().name, "reason": error.details(), "again_in": round(wait, 1)}
                log.warning("not registered", extra=extra)
                await asyncio.sleep(wait)
                continue
            identity = Identity.of(key, answer.certificate_chain)
            self._store.save(identity)
            log.info(
                "registered", extra={"node_id": identity.node_id, "until": identity.not_after.isoformat()}
            )
            return identity

    async def _renew_when_due(self, identity: Identity, connection: asyncio.Task[Lost]) -> Identity | None:
        """Waits for the end of the connection, or returns a new identity before that."""
        due = identity.renew_at.timestamp()
        while not connection.done():
            # In small steps by the wall clock: a machine that slept has missed time.
            wait = min(60.0, max(0.0, due - time.time()))
            await asyncio.wait({connection}, timeout=wait)
            if connection.done() or time.time() < due:
                continue
            key, csr = new_request()
            request = pb.RenewCertificateRequest(certificate_signing_request=csr)
            answered = pb.RenewCertificateResponse
            try:
                answer = await self._call("AgentControl/RenewCertificate", request, answered, identity)
            except grpc.aio.AioRpcError as error:
                extra = {"code": error.code().name, "reason": error.details()}
                log.warning("the certificate was not renewed", extra=extra)
                due = time.time() + RENEW_AGAIN_SECONDS
                continue
            new = Identity.of(key, answer.certificate_chain)
            self._store.save(new)
            log.info("certificate renewed", extra={"until": new.not_after.isoformat()})
            return new
        return None

    async def _connect(self, identity: Identity) -> Lost:
        started, greeted = time.monotonic(), False

        def lost(code: str, detail: str) -> Lost:
            return Lost(code, detail, greeted, time.monotonic() - started)

        async with self._channel(self._config.control_address, identity) as channel:
            method: Any = channel.stream_stream(
                "/nexus.worker.v1.AgentControl/Connect",
                request_serializer=pb.AgentMessage.SerializeToString,
                response_deserializer=pb.ControlMessage.FromString,
            )
            stream = method()
            try:
                inventory = self._inventory
                hello = pb.Hello(agent_version=__version__, protocol_version=PROTOCOL, inventory=inventory)
                async with asyncio.timeout(ANSWER_SECONDS):
                    await stream.write(self._message(hello=hello))
                    greeting = await stream.read()
                if greeting is not grpc.aio.EOF:
                    if greeting.WhichOneof("body") != "hello_ack":
                        return lost("PROTOCOL", "the first answer was not HelloAck")
                    greeted = True
                    self._apply(greeting.hello_ack.settings)
                    log.info("connected", extra={"node": identity.node_id, "waiting": len(self._buffer)})
                    await self._talk(stream, inventory.version)
            except TimeoutError:
                return lost("NO_ANSWER", "the control plane did not greet")
            except (grpc.aio.AioRpcError, asyncio.InvalidStateError):
                pass  # the stream is over, and says why below
            return lost((await stream.code()).name, await stream.details() or "")

    async def _talk(self, stream: Any, known_version: int) -> None:
        """Until the server ends the stream."""
        sending = asyncio.create_task(self._send(stream, known_version))
        reading = asyncio.create_task(self._receive(stream))
        try:
            done, _ = await asyncio.wait({sending, reading}, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            for task in (sending, reading):
                task.cancel()
            await asyncio.gather(sending, reading, return_exceptions=True)

    async def _send(self, stream: Any, known_version: int) -> None:
        """An inventory has the number 0 and is not buffered: every Hello brings the current one."""
        sent = 0
        while True:
            self._buffer.changed.clear()
            if self._inventory_wanted or self._inventory.version != known_version:
                known_version, self._inventory_wanted = self._inventory.version, False
                await stream.write(self._message(inventory=self._inventory))
            for sequence, message in self._buffer.after(sent):
                await stream.write(message)
                sent = sequence
            await self._buffer.changed.wait()

    async def _receive(self, stream: Any) -> None:
        while (message := await stream.read()) is not grpc.aio.EOF:
            match message.WhichOneof("body"):
                case "ack":
                    self._buffer.confirm(message.ack.up_to_sequence)
                case "settings":
                    self._apply(message.settings)
                case "request_inventory":
                    self._inventory_wanted = True  # only one task may write to the stream
                    self._buffer.changed.set()
                case "stop":
                    error = "this version does not manage containers"
                    self._report(
                        command_result=pb.CommandResult(
                            command_id=message.stop.command_id, success=False, error=error
                        )
                    )
                case other:
                    log.warning("unknown message from the control plane", extra={"kind": other})

    def _apply(self, settings: pb.Settings) -> None:
        if settings.HasField("heartbeat_interval"):
            self._settings.heartbeat_interval.CopyFrom(settings.heartbeat_interval)
        if settings.HasField("sample_interval"):
            self._settings.sample_interval.CopyFrom(settings.sample_interval)
        if settings.gpu_temperature_limit_c > 0:
            self._settings.gpu_temperature_limit_c = settings.gpu_temperature_limit_c
