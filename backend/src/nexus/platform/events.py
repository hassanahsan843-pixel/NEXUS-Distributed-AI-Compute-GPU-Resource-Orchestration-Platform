"""Form of the events (docs/api/events.md). Each module defines the data of its own events as a subclass."""

import re
from datetime import datetime
from typing import Any, ClassVar, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

CHANNEL = "nexus_outbox"
Topic = Literal["nexus.jobs", "nexus.nodes", "nexus.training", "nexus.platform"]
TYPE = r"^[a-z]+(_[a-z]+)*\.[a-z]+(_[a-z]+)*\.v[1-9][0-9]*$"


EVENTS: dict[str, "type[EventData]"] = {}


class EventData(BaseModel):
    """Example: class JobSubmitted(EventData, type="job.submitted.v1", topic="nexus.jobs")."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    type: ClassVar[str]
    topic: ClassVar[Topic]

    def __init_subclass__(cls, *, type: str, topic: Topic) -> None:
        super().__init_subclass__()
        if not re.fullmatch(TYPE, type):
            raise TypeError(f"event type {type!r} must look like job.submitted.v1")
        if type in EVENTS:
            raise TypeError(f"event type {type} is defined twice")
        cls.type, cls.topic = type, topic
        EVENTS[type] = cls


class Envelope(BaseModel):
    """What a consumer receives. It can arrive twice, late or out of order."""

    model_config = ConfigDict(extra="ignore", frozen=True)  # a newer sender may add fields

    id: UUID
    type: str = Field(pattern=TYPE)
    occurred_at: AwareDatetime
    org_id: UUID | None
    entity_id: UUID
    entity_version: int = Field(ge=1)
    trace_id: str | None = Field(pattern="^[0-9a-f]{32}$")
    data: dict[str, Any]

    @classmethod
    def from_row(
        cls,
        id: UUID,
        type: str,
        org_id: UUID | None,
        created_at: datetime,
        trace_id: str | None,
        payload: Any,
    ) -> "Envelope":
        return cls(id=id, type=type, org_id=org_id, occurred_at=created_at, trace_id=trace_id, **payload)


def schemas() -> dict[str, dict[str, Any]]:
    """The contract in contracts/events: one file for the envelope and one for the data of each event."""
    models: dict[str, type[BaseModel]] = {"envelope": Envelope, **EVENTS}
    return {f"{name}.json": model.model_json_schema() for name, model in models.items()}
