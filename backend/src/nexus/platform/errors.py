"""Errors with a stable code. The gateway turns them into problem responses (API guide, section 4)."""

from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class FieldError:
    field: str
    code: str
    message: str


class NexusError(Exception):
    """An expected failure. Title and detail are shown to the caller, so they hold no internals."""

    status = 500
    code = "INTERNAL_ERROR"
    title = "Something went wrong on our side"

    def __init__(self, detail: str | None = None, *, errors: Sequence[FieldError] = ()) -> None:
        super().__init__(detail or self.title)
        self.detail = detail
        self.errors = tuple(errors)


class NotReady(NexusError):
    status = 503
    code = "NOT_READY"
    title = "The process cannot serve requests now"
