"""Errors with a stable code. The gateway turns them into problem responses (API guide, section 4)."""

from collections.abc import Mapping, Sequence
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
        self.headers: Mapping[str, str] = {}


class NotAuthenticated(NexusError):
    status = 401
    code = "NOT_AUTHENTICATED"
    title = "Log in first"

    def __init__(self, detail: str | None = None) -> None:
        super().__init__(detail)
        self.headers = {"WWW-Authenticate": "Bearer"}


class TokenExpired(NotAuthenticated):
    code = "TOKEN_EXPIRED"
    title = "The access token has expired"


class NotPermitted(NexusError):
    status = 403
    code = "NOT_PERMITTED"
    title = "You are not permitted to do this"


class ScopeMissing(NotPermitted):
    code = "SCOPE_MISSING"
    title = "The API key does not have this scope"


class MalformedRequest(NexusError):
    status = 400
    code = "MALFORMED_REQUEST"
    title = "The request cannot be read"


class OrganizationRequired(NexusError):
    status = 400
    code = "ORGANIZATION_REQUIRED"
    title = "Choose an organization with the header X-Org-Id"


class NameTaken(NexusError):
    status = 409
    code = "NAME_TAKEN"
    title = "This name is in use already"


class InvalidState(NexusError):
    status = 409
    code = "INVALID_STATE"
    title = "This is not possible in the current state"


class PasswordChangeRequired(NexusError):
    status = 403
    code = "PASSWORD_CHANGE_REQUIRED"
    title = "Choose your own password first"


class NotFound(NexusError):
    status = 404
    code = "NOT_FOUND"
    title = "Not found"


class InvalidCursor(NexusError):
    status = 400
    code = "INVALID_CURSOR"
    title = "The cursor is not valid"


class ValidationFailed(NexusError):
    status = 422
    code = "VALIDATION_FAILED"
    title = "Some values are not valid"

    def __init__(self, field: str, message: str, code: str = "VALIDATION_FAILED") -> None:
        super().__init__(errors=[FieldError(field, code, message)])


class RateLimited(NexusError):
    status = 429
    code = "RATE_LIMITED"
    title = "Too many requests"

    def __init__(self, retry_after: int) -> None:
        super().__init__(f"Try again in {retry_after} seconds")
        self.headers = {"Retry-After": str(retry_after)}


class IdempotencyMismatch(NexusError):
    status = 409
    code = "IDEMPOTENCY_MISMATCH"
    title = "This Idempotency-Key was already used for a different request"


class RequestInProgress(NexusError):
    status = 409
    code = "REQUEST_IN_PROGRESS"
    title = "The same request is still being processed"


class NotReady(NexusError):
    status = 503
    code = "NOT_READY"
    title = "The process cannot serve requests now"
