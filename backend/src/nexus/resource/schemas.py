"""Bodies of the endpoints (docs/api/openapi.yaml) and what an agent reports (docs/api/worker.proto)."""

import logging
import re
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)

from nexus.platform.http import Input
from nexus.resource.domain import GpuHealth, NodeState

log = logging.getLogger(__name__)

Provider = Literal["MANUAL", "SIMULATED", "TERRAFORM"]
Count = Annotated[int, Field(ge=0, le=10_000, json_schema_extra={"format": "int64"})]
Size = Annotated[int, Field(ge=0, lt=2**63)]
Short = Annotated[str, Field(max_length=253, pattern=r"^[^\x00-\x1f]*$")]


class NodePoolCreate(Input):
    name: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=2, max_length=80, pattern=r"^[^\x00-\x1f]+$"),
    ]
    provider: Provider
    dedicated_to_org: UUID | None = None
    node_template: Annotated[dict[str, Any], Field(default_factory=dict)]
    min_nodes: Count = 0
    max_nodes: Count = 100


class NodePool(BaseModel):
    id: UUID
    name: str
    provider: Provider
    dedicated_to_org: UUID | None = None
    node_template: dict[str, Any]
    min_nodes: Annotated[int, Field(json_schema_extra={"format": "int64"})]
    max_nodes: Annotated[int, Field(json_schema_extra={"format": "int64"})]
    schedule: list[dict[str, Any]]


class NodePoolPage(BaseModel):
    items: list[NodePool]
    next_cursor: str | None = None


class BootstrapToken(BaseModel):
    token: str
    expires_at: datetime


Whole = Annotated[int, Field(json_schema_extra={"format": "int64"})]


class Capacity(BaseModel):
    """What exists, what jobs may use, and what they have reserved. `available` is measured (FR-RES-07)."""

    total: Whole
    allocatable: Whole
    allocated: Whole
    available: Whole | None = None


class Gpu(BaseModel):
    """A measurement that is missing is not available. It is never shown as zero (FR-RES-04)."""

    id: UUID
    node_id: UUID
    uuid: str
    index: Whole
    model: str
    architecture: str | None = None
    memory_total_bytes: Whole
    memory_used_bytes: Whole | None = None
    utilization_pct: float | None = None
    temperature_c: float | None = None
    power_watts: float | None = None
    health: GpuHealth
    allocated: bool
    job_id: UUID | None = None
    simulated: bool
    sampled_at: datetime | None = None


class GpuPage(BaseModel):
    items: list[Gpu]
    next_cursor: str | None = None


class Node(BaseModel):
    id: UUID
    pool_id: UUID
    hostname: str
    state: NodeState
    cordoned: bool
    simulated: bool
    labels: dict[str, Any]
    cpu_millis: Capacity
    memory_bytes: Capacity
    disk_free_bytes: Whole | None = None
    network: list[dict[str, Any]]
    gpus: list[Gpu]
    agent_version: str | None = None
    last_heartbeat_at: datetime | None = None
    heartbeat_age_seconds: float | None = None


class NodePage(BaseModel):
    items: list[Node]
    next_cursor: str | None = None


class Report(BaseModel):
    """From an agent. A newer agent may send more fields."""

    model_config = ConfigDict(extra="ignore", hide_input_in_errors=True)


class NetworkInterface(Report):
    name: Short
    address: Short = ""
    speed_mbps: Size | None = None
    rdma: bool = False


class Inventory(Report):
    """What a node row needs. Its GPUs are stored from the inventory of the control stream."""

    hostname: Annotated[str, Field(pattern=r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")]
    kubernetes_node_name: Short = ""
    cpu_total_millis: Annotated[Size, Field(gt=0)]
    cpu_allocatable_millis: Size = 0
    memory_total_bytes: Annotated[Size, Field(gt=0)]
    memory_allocatable_bytes: Size = 0
    disk_total_bytes: Size = 0
    networks: Annotated[list[NetworkInterface], Field(max_length=64)] = []
    labels: Annotated[dict[Short, Short], Field(max_length=64)] = {}
    simulated: bool = False

    @model_validator(mode="after")
    def _check(self) -> "Inventory":
        if self.cpu_allocatable_millis > self.cpu_total_millis:
            raise ValueError("cpu_allocatable_millis is more than the total")
        if self.memory_allocatable_bytes > self.memory_total_bytes:
            raise ValueError("memory_allocatable_bytes is more than the total")
        return self


class AgentVersion(Report):
    agent_version: Annotated[str, Field(pattern=r"^[0-9A-Za-z][0-9A-Za-z.+-]{0,39}$")]


class Registration(AgentVersion):
    bootstrap_token: Annotated[str, Field(min_length=1, max_length=200)]
    certificate_signing_request: Annotated[bytes, Field(max_length=8192)]
    inventory: Inventory


# ---- the control stream
GpuNumber = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9/-]{3,99}$")]
Health = Annotated[GpuHealth, BeforeValidator(lambda v: str(v).removeprefix("GPU_HEALTH_"))]


class GpuReport(Report):
    uuid: GpuNumber
    index: Annotated[int, Field(ge=0, le=1023)] = 0
    model: Annotated[Short, Field(min_length=1)]
    architecture: Short = ""
    memory_total_bytes: Size = 0
    driver_version: Short = ""
    cuda_version: Short = ""


class GpuLink(Report):
    gpu_a: Annotated[int, Field(ge=0, le=1023)] = 0
    gpu_b: Annotated[int, Field(ge=0, le=1023)] = 0
    kind: Annotated[Short, BeforeValidator(lambda v: str(v).removeprefix("KIND_"))] = "UNSPECIFIED"


class FullInventory(Inventory):
    version: Annotated[Size, Field(gt=0)]
    gpus: Annotated[list[GpuReport], Field(max_length=64)] = []
    links: Annotated[list[GpuLink], Field(max_length=2016)] = []

    @model_validator(mode="after")
    def _different(self) -> "FullInventory":
        if len({gpu.uuid for gpu in self.gpus}) < len(self.gpus):
            raise ValueError("a GPU is listed twice")
        return self


class Hello(AgentVersion):
    session_id: UUID
    inventory: FullInventory


class Sample(Report):
    uuid: GpuNumber
    health: Health
    memory_used_bytes: Size | None = None
    utilization_pct: Annotated[float | None, Field(ge=0, le=100)] = None
    temperature_c: Annotated[float | None, Field(ge=-273, le=1000)] = None
    power_watts: Annotated[float | None, Field(ge=0, lt=99_999)] = None


def _usable(samples: Any) -> list[Sample]:
    """One strange sample must not make the whole node look dead."""
    found = []
    for sample in samples if isinstance(samples, list) else []:
        try:
            found.append(Sample.model_validate(sample))
        except ValidationError as error:
            fields = [".".join(map(str, e["loc"])) for e in error.errors(include_input=False)]
            log.warning("a GPU sample is not usable", extra={"fields": fields})
    return found


class Heartbeat(Report):
    inventory_version: Size = 0
    memory_available_bytes: Size = 0
    disk_free_bytes: Size = 0
    gpus: Annotated[list[Sample], BeforeValidator(_usable)] = []
    containers_reconciled: bool = False


class GpuEvent(Report):
    uuid: GpuNumber
    health: Health
    reason: Annotated[str, BeforeValidator(lambda v: re.sub(r"[\x00-\x1f]+", " ", str(v))[:500])] = ""
