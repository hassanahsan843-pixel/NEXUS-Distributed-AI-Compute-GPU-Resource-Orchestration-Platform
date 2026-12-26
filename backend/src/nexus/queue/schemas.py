"""Bodies of the endpoints of queues."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel

Priority = Literal["LOW", "NORMAL", "HIGH", "CRITICAL"]


class Queue(BaseModel):
    id: UUID
    name: str
    team_id: UUID | None = None
    weight: float
    max_queued: int
    max_wait_seconds: int | None = None
    max_priority: Priority
    paused: bool
    depth: int
    oldest_wait_seconds: float | None = None
    version: int


class QueuePage(BaseModel):
    items: list[Queue]
    next_cursor: str | None = None
