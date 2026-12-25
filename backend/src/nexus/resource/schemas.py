"""Bodies of the endpoints (docs/api/openapi.yaml) and what an agent reports (docs/api/worker.proto)."""

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from nexus.platform.http import Input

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
