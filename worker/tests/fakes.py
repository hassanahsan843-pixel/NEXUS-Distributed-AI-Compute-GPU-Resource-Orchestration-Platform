"""NVML with recorded answers, and a control plane that tests can direct."""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import suppress
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import grpc
import pynvml as nvml
import pytest
from nexus.resource import certificates
from nexus.resource.certificates import CertificateAuthority, create_authority, peer_of, request_key

from nexus_agent import worker_pb2 as pb

A2000 = {  # recorded on 2026-12-25: driver 580.92 on WSL2
    "UUID": "GPU-f3a00c7e-2ef8-deea-8791-a328d8125dd0",
    "Name": "NVIDIA RTX A2000 Laptop GPU",
    "Architecture": nvml.NVML_DEVICE_ARCH_AMPERE,
    "total": 4294967296,
    "used": 0,
    "utilization": 0,
    "Temperature": 56,
    "PowerUsage": 20318,
    "TotalEccErrors": nvml.NVML_ERROR_NOT_SUPPORTED,
}
H100 = {
    "Name": "NVIDIA H100 80GB HBM3",
    "Architecture": nvml.NVML_DEVICE_ARCH_HOPPER,
    "total": 85520809984,
    "used": 5 * 2**30,
    "utilization": 97,
    "Temperature": 61,
    "PowerUsage": 655000,
    "TotalEccErrors": 0,
}


class FakeNvml:
    """An integer in place of an answer that is an NVML error code raises that error."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.gpus: list[dict[str, Any]] = []
        self.init_error = self.starts = 0
        self.old_driver = False
        self.saves_power = self.asked = False  # then the utilization is given once after each start
        self.wait: Callable[[], object] = lambda: None
        self.links: dict[tuple[int, int], int] = {}
        self.nvlinks: set[tuple[int, int]] = set()
        for name in ("UUID", "Name", "Architecture", "PowerUsage"):
            monkeypatch.setattr(nvml, f"nvmlDeviceGet{name}", lambda gpu, name=name: self.answer(gpu, name))
        monkeypatch.setattr(nvml, "nvmlDeviceGetTemperature", lambda gpu, _: self.answer(gpu, "Temperature"))
        monkeypatch.setattr(
            nvml, "nvmlDeviceGetTotalEccErrors", lambda gpu, *_: self.answer(gpu, "TotalEccErrors")
        )
        monkeypatch.setattr(nvml, "nvmlDeviceGetUtilizationRates", self.utilization)
        monkeypatch.setattr(nvml, "nvmlDeviceGetMemoryInfo", self.memory)
        monkeypatch.setattr(nvml, "nvmlDeviceGetCount", lambda: len(self.gpus))
        monkeypatch.setattr(nvml, "nvmlDeviceGetHandleByIndex", self.by_index)
        monkeypatch.setattr(nvml, "nvmlDeviceGetHandleByUUID", self.by_uuid)
        monkeypatch.setattr(nvml, "nvmlDeviceGetP2PStatus", self.p2p)
        monkeypatch.setattr(nvml, "nvmlDeviceGetTopologyCommonAncestor", self.ancestor)
        monkeypatch.setattr(nvml, "nvmlSystemGetDriverVersion", lambda: "580.92")
        monkeypatch.setattr(nvml, "nvmlSystemGetCudaDriverVersion_v2", lambda: 13000)
        monkeypatch.setattr(nvml, "nvmlInit", self.init)
        monkeypatch.setattr(nvml, "nvmlShutdown", lambda: None)

    def init(self) -> None:
        self.starts += 1
        self.asked = False
        if self.init_error:
            raise nvml.NVMLError(self.init_error)

    def answer(self, gpu: dict[str, Any], name: str) -> Any:
        self.wait()
        value = gpu[name]
        if name in gpu.get("fails", {}):
            raise nvml.NVMLError(gpu["fails"][name])
        if name == "TotalEccErrors" and value == nvml.NVML_ERROR_NOT_SUPPORTED:
            raise nvml.NVMLError(value)
        return value

    def utilization(self, gpu: dict[str, Any]) -> Any:
        if self.saves_power and self.asked:
            raise nvml.NVMLError(nvml.NVML_ERROR_UNKNOWN)
        self.asked = True
        rates = nvml.c_nvmlUtilization_t()
        rates.gpu = self.answer(gpu, "utilization")
        return rates

    def memory(self, gpu: dict[str, Any], version: int | None = None) -> Any:
        if version and self.old_driver:
            raise nvml.NVMLError(nvml.NVML_ERROR_FUNCTION_NOT_FOUND)
        info = nvml.c_nvmlMemory_v2_t() if version else nvml.c_nvmlMemory_t()
        reserved = 0 if version else 140509184
        info.total, info.used = self.answer(gpu, "total"), self.answer(gpu, "used") + reserved
        return info

    def by_index(self, index: int) -> dict[str, Any]:
        self.answer(self.gpus[index], "UUID")
        return self.gpus[index]

    def by_uuid(self, uuid: str) -> dict[str, Any]:
        for gpu in self.gpus:
            if gpu["UUID"] == uuid:
                self.answer(gpu, "UUID")
                return gpu
        raise nvml.NVMLError(nvml.NVML_ERROR_NOT_FOUND)

    def pair(self, a: dict[str, Any], b: dict[str, Any]) -> tuple[int, int]:
        return self.gpus.index(a), self.gpus.index(b)

    def p2p(self, a: dict[str, Any], b: dict[str, Any], _: int) -> int:
        linked = self.pair(a, b) in self.nvlinks
        return int(nvml.NVML_P2P_STATUS_OK if linked else nvml.NVML_P2P_STATUS_NOT_SUPPORTED)

    def ancestor(self, a: dict[str, Any], b: dict[str, Any]) -> int:
        if (found := self.links.get(self.pair(a, b))) is None:
            raise nvml.NVMLError(nvml.NVML_ERROR_NOT_SUPPORTED)
        return found


class ControlPlane:
    """Speaks the real protocol with real certificates. Tests decide what it answers."""

    def __init__(self) -> None:
        self.pair = create_authority()
        self.authority = CertificateAuthority(*self.pair)
        self.life = self.renewed_life = timedelta(hours=24)  # of the certificates it gives
        self.tokens = {"good"}
        self.received: list[pb.AgentMessage] = []
        self.hellos: list[pb.AgentMessage] = []
        self.serials: list[str] = []  # of the certificate of each connection
        self.registrations: list[pb.RegisterRequest] = []
        self.renewals = 0
        self.refuse: list[grpc.StatusCode] = []  # for the next calls of any kind
        self.refuse_renewal = False
        self.removed: set[str] = set()
        self.acknowledge = True
        self.settings = pb.Settings()
        self.settings.heartbeat_interval.FromSeconds(1)
        self.settings.sample_interval.FromSeconds(1)
        self.outgoing: asyncio.Queue[pb.ControlMessage | None] = asyncio.Queue()
        self.arrived = asyncio.Event()
        self.ports = 0, 0
        self._server: Any = None

    async def start(self) -> None:
        self._server = grpc.aio.server(options=[("grpc.so_reuseport", 0)])
        register = grpc.unary_unary_rpc_method_handler(
            self._register, pb.RegisterRequest.FromString, pb.RegisterResponse.SerializeToString
        )
        renew = grpc.unary_unary_rpc_method_handler(
            self._renew, pb.RenewCertificateRequest.FromString, pb.RenewCertificateResponse.SerializeToString
        )
        connect = grpc.stream_stream_rpc_method_handler(
            self._connect, pb.AgentMessage.FromString, pb.ControlMessage.SerializeToString
        )
        control: dict[str, Any] = {"Connect": connect, "RenewCertificate": renew}
        self._server.add_generic_rpc_handlers(
            [
                grpc.method_handlers_generic_handler(
                    "nexus.worker.v1.AgentBootstrap", {"Register": register}
                ),
                grpc.method_handlers_generic_handler("nexus.worker.v1.AgentControl", control),
            ]
        )
        key, issued = self.authority.server(["localhost"])
        pair, bundle = [(key, issued.chain)], self.authority.bundle
        mutual = grpc.ssl_server_credentials(pair, bundle, require_client_auth=True)
        self.ports = (
            self._server.add_secure_port(f"127.0.0.1:{self.ports[0]}", mutual),
            self._server.add_secure_port(f"127.0.0.1:{self.ports[1]}", grpc.ssl_server_credentials(pair)),
        )
        await self._server.start()

    async def stop(self) -> None:
        if self._server:
            await self._server.stop(0)
            self._server = None

    async def until(self, true: Callable[[], object], seconds: float = 12) -> None:
        async with asyncio.timeout(seconds):
            while not true():
                self.arrived.clear()
                with suppress(TimeoutError):
                    await asyncio.wait_for(self.arrived.wait(), 0.2)

    def bodies(self, kind: str) -> list[Any]:
        return [getattr(m, kind) for m in self.received if m.WhichOneof("body") == kind]

    async def _refusal(self, context: Any) -> None:
        if self.refuse:
            await context.abort(self.refuse.pop(0), "as the test wants")

    def _issue(self, node: UUID, request: bytes, life: timedelta) -> tuple[bytes, Any]:
        before, certificates.NODE_LIFE = certificates.NODE_LIFE, life
        try:
            issued = self.authority.node(node, request_key(request))
        finally:
            certificates.NODE_LIFE = before
        return issued.chain, issued.not_after

    async def _register(self, request: pb.RegisterRequest, context: Any) -> pb.RegisterResponse:
        self.registrations.append(request)
        await self._refusal(context)
        if request.bootstrap_token not in self.tokens:
            await context.abort(grpc.StatusCode.UNAUTHENTICATED, "The bootstrap token is not valid")
        self.tokens.remove(request.bootstrap_token)
        node = uuid4()
        chain, end = self._issue(node, request.certificate_signing_request, self.life)
        return pb.RegisterResponse(node_id=str(node), certificate_chain=chain, not_after=end)

    async def _renew(self, request: pb.RenewCertificateRequest, context: Any) -> pb.RenewCertificateResponse:
        self.renewals += 1
        self.arrived.set()
        if self.refuse_renewal:
            await context.abort(grpc.StatusCode.UNAVAILABLE, "as the test wants")
        peer = peer_of(context.auth_context()["x509_pem_cert"][0])
        assert peer is not None
        chain, end = self._issue(peer.node_id, request.certificate_signing_request, self.renewed_life)
        return pb.RenewCertificateResponse(certificate_chain=chain, not_after=end)

    async def _connect(self, messages: AsyncIterator[pb.AgentMessage], context: Any) -> AsyncIterator[Any]:
        await self._refusal(context)
        peer = peer_of(context.auth_context()["x509_pem_cert"][0])
        assert peer is not None
        if str(peer.node_id) in self.removed:
            await context.abort(grpc.StatusCode.UNAUTHENTICATED, "the node was removed")
        hello = await anext(messages)
        assert hello.WhichOneof("body") == "hello"
        self.hellos.append(hello)
        self.serials.append(peer.serial)
        self.arrived.set()
        yield pb.ControlMessage(hello_ack=pb.HelloAck(settings=self.settings))

        async def receive() -> None:
            async for message in messages:
                self.received.append(message)
                self.arrived.set()
                if self.acknowledge and message.sequence:
                    ack = pb.Ack(up_to_sequence=message.sequence)
                    self.outgoing.put_nowait(pb.ControlMessage(ack=ack))

        receiving = asyncio.create_task(receive())
        try:
            while (message := await self.outgoing.get()) is not None:  # None ends the stream
                yield message
        finally:
            receiving.cancel()
