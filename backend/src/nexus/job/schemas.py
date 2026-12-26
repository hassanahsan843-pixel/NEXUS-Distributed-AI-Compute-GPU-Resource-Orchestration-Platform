"""Bodies of the endpoints of jobs. Rules that need more than one field or the database are in rules.py."""

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field, StringConstraints, WithJsonSchema

from nexus.job.domain import MEMORY, JobState, JobType
from nexus.platform.http import FieldProblem, Input
from nexus.queue.service import Priority

Memory = Annotated[str, StringConstraints(pattern=MEMORY)]
GpuMemory = Annotated[
    str,
    StringConstraints(pattern=f"^auto$|{MEMORY}"),
    WithJsonSchema({"oneOf": [{"type": "string", "pattern": MEMORY}, {"type": "string", "const": "auto"}]}),
]


class Resources(Input):
    """Per node."""

    cpu: Annotated[float, Field(ge=0.1)]
    memory: Memory
    gpu: Annotated[int, Field(ge=0, le=16)] = 0
    gpu_type: list[str] = Field(default_factory=list)
    gpu_memory: GpuMemory | None = None


class Execution(Input):
    framework: Literal["pytorch", "none"] = "none"
    image: str
    command: Annotated[list[str], Field(min_length=1)]
    env: dict[str, str] = Field(default_factory=dict)
    secrets: list[str] = Field(default_factory=list)
    timeout_seconds: Annotated[int, Field(ge=60)] = 86400


class Data(Input):
    dataset: str | None = None
    mount_path: str = "/data"


class Distributed(Input):
    nodes: Annotated[int, Field(ge=1, le=64)] = 1
    strategy: Literal["SINGLE", "DDP", "FSDP", "MODEL_PARALLEL", "PIPELINE"] = "SINGLE"
    backend: Literal["auto", "nccl", "gloo"] = "auto"


class Training(Input):
    experiment: str | None = None
    hyperparameters: dict[str, Any] = Field(default_factory=dict)
    model_profile: dict[str, Any] = Field(default_factory=dict)


class Scheduling(Input):
    priority: Priority = "NORMAL"
    preemptible: bool = False
    deadline_at: AwareDatetime | None = None
    max_wait_seconds: Annotated[int | None, Field(ge=60)] = None
    affinity: dict[str, Any] = Field(default_factory=dict)


class Recovery(Input):
    retries: Annotated[int, Field(ge=0, le=10)] = 0
    max_recoveries: Annotated[int, Field(ge=0, le=50)] = 5
    checkpointing: bool = False
    checkpoint_interval_seconds: Annotated[int, Field(ge=30)] = 600
    keep_last: Annotated[int, Field(ge=1, le=20)] = 3


class JobSpec(Input):
    name: Annotated[str, Field(min_length=1, max_length=120)]
    type: JobType
    team_id: UUID | None = None
    queue: str = "default"
    resources: Resources
    execution: Execution
    data: Data = Data()
    distributed: Distributed = Distributed()
    training: Training = Training()
    scheduling: Scheduling = Scheduling()
    recovery: Recovery = Recovery()


class Job(BaseModel):
    id: UUID
    name: str
    type: JobType
    state: JobState
    reason: str | None = None
    reason_text: str | None = None
    queue_id: UUID
    queue_position: int | None = None
    team_id: UUID
    submitted_by: UUID
    spec: JobSpec
    version: int
    current_attempt: int
    retries_used: int
    recoveries_used: int
    retried_from: UUID | None = None
    cancel_requested: bool
    simulated: bool
    submitted_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


class JobPage(BaseModel):
    items: list[Job]
    next_cursor: str | None = None


class JobEvent(BaseModel):
    id: UUID
    kind: str
    from_state: JobState | None = None
    to_state: JobState | None = None
    reason: str | None = None
    attempt_no: int | None = None
    actor: str
    created_at: datetime


class JobEventPage(BaseModel):
    items: list[JobEvent]
    next_cursor: str | None = None


class ValidationReport(BaseModel):
    valid: bool
    errors: list[FieldProblem]
    warnings: list[FieldProblem]
    fit: Literal["NOW", "LATER", "NEVER"]
    quota_remaining: dict[str, Any]
