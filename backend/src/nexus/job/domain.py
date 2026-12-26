"""Rules of jobs: units, states and their transitions, and the events. No input or output."""

import re
from decimal import Decimal
from typing import Literal, get_args
from uuid import UUID

from nexus.platform.errors import InvalidState
from nexus.platform.events import EventData

JobType = Literal[
    "TRAINING", "FINE_TUNING", "EVALUATION", "INFERENCE", "PREPROCESSING", "DISTRIBUTED_TRAINING", "BATCH"
]
JobState = Literal[
    "SUBMITTED",
    "VALIDATING",
    "QUEUED",
    "SCHEDULED",
    "ALLOCATING",
    "RUNNING",
    "COMPLETED",
    "FAILED",
    "CANCELLED",
    "RETRYING",
    "SUSPENDED",
    "RECOVERING",
]
STATES: tuple[JobState, ...] = get_args(JobState)
FINAL: frozenset[JobState] = frozenset({"COMPLETED", "FAILED", "CANCELLED"})
# LLD, section 3. The database has the same list in job_transitions, and a test compares them.
_NEXT: dict[JobState, tuple[JobState, ...]] = {
    "SUBMITTED": ("VALIDATING",),
    "VALIDATING": ("QUEUED", "FAILED"),
    "QUEUED": ("SCHEDULED", "FAILED"),
    "SCHEDULED": ("ALLOCATING", "QUEUED"),
    "ALLOCATING": ("RUNNING", "QUEUED", "FAILED"),
    "RUNNING": ("COMPLETED", "FAILED", "RETRYING", "RECOVERING", "SUSPENDED"),
    "RETRYING": ("QUEUED",),
    "RECOVERING": ("QUEUED", "FAILED"),
    "SUSPENDED": ("QUEUED",),
}
TRANSITIONS = frozenset(
    {(before, after) for before, following in _NEXT.items() for after in following}
    | {(before, "CANCELLED") for before in STATES if before not in FINAL}
)
# Why a job is in its state, for people.
REASONS = {
    "WAITING_FOR_VALIDATION": "The job is stored and will be checked",
    "WAITING_FOR_SCHEDULER": "The job is valid and waits for a free place",
    "VALIDATION_FAILED": "The check found a problem",
}


def check_transition(before: JobState, after: JobState) -> None:
    if (before, after) not in TRANSITIONS:
        raise InvalidState(f"A job in the state {before} cannot become {after}")


class JobSubmitted(EventData, type="job.submitted.v1", topic="nexus.jobs"):
    job_type: JobType
    team_id: UUID
    queue_id: UUID


class JobStateChanged(EventData, type="job.state_changed.v1", topic="nexus.jobs"):
    from_state: JobState
    to_state: JobState
    reason: str | None
    attempt_no: int | None
    team_id: UUID | None = None  # missing in events before v0.1.0


# ---- units: exact integers, or a refusal with a text for people
MOST = 2**63 - 1
MEMORY = r"^[0-9]+(\.[0-9]+)?(Mi|Gi|Ti)$"
_UNITS = {"Mi": 2**20, "Gi": 2**30, "Ti": 2**40}


def _whole(value: Decimal, smallest: str) -> int:
    if value > MOST:
        raise ValueError("this is too large")
    if value != value.to_integral_value():
        raise ValueError(f"this is finer than {smallest}")
    return int(value)


def cpu_millis(cores: float) -> int:
    return _whole(Decimal(repr(cores)) * 1000, "one thousandth of a core")


def memory_bytes(text: str) -> int:
    if len(text) > 40 or not re.fullmatch(MEMORY, text):
        raise ValueError("write a number with Mi, Gi or Ti, for example 32Gi")
    size = _whole(Decimal(text[:-2]) * _UNITS[text[-2:]], "one byte")
    if size == 0:
        raise ValueError("this must be more than zero")
    return size
