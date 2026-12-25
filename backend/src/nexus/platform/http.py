"""What the routers of the modules share: the caller, pages of a list, and the form of an error."""

import base64
import binascii
import ipaddress
from dataclasses import dataclass
from typing import Annotated, Any
from uuid import UUID

from fastapi import Depends, Query, Request
from pydantic import BaseModel

from nexus.platform.errors import InvalidCursor


class FieldProblem(BaseModel):
    field: str
    code: str
    message: str


class Problem(BaseModel):
    type: str
    title: str
    status: int
    code: str
    detail: str | None = None
    trace_id: str
    errors: list[FieldProblem] | None = None


def problems(*statuses: int) -> dict[int | str, dict[str, Any]]:
    """The errors an endpoint declares in the API document."""
    return {status: {"model": Problem} for status in statuses}


@dataclass(frozen=True, slots=True)
class Client:
    address: str | None
    user_agent: str | None


def _client(request: Request) -> Client:
    try:
        address = str(ipaddress.ip_address(request.client.host)) if request.client else None
    except ValueError:
        address = None
    return Client(address, (request.headers.get("user-agent") or "")[:200] or None)


@dataclass(frozen=True, slots=True)
class Principal:
    """The authenticated caller. The gateway sets it before any endpoint runs."""

    user_id: UUID
    session_id: UUID
    org_id: UUID | None
    is_super_admin: bool
    must_change_password: bool


def _principal(request: Request) -> Principal:
    principal: Principal = request.state.principal
    return principal


FromClient = Annotated[Client, Depends(_client)]
Caller = Annotated[Principal, Depends(_principal)]


@dataclass(frozen=True, slots=True)
class Page:
    limit: int
    after: UUID | None


def _page(limit: Annotated[int, Query(ge=1, le=200)] = 50, cursor: str | None = None) -> Page:
    if cursor is None:
        return Page(limit, None)
    try:
        return Page(limit, UUID(bytes=base64.b64decode(cursor + "==", altchars=b"-_", validate=True)))
    except (ValueError, binascii.Error):
        raise InvalidCursor from None


def cursor_of(last: UUID) -> str:
    return base64.urlsafe_b64encode(last.bytes).decode().rstrip("=")


Paging = Annotated[Page, Depends(_page)]
