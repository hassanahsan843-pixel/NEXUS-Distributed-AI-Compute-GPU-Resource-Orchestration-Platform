"""What the routers of the modules share: the caller, pages of a list, and the form of an error."""

import base64
import binascii
import ipaddress
from dataclasses import dataclass
from typing import Annotated, Any
from uuid import UUID

from fastapi import Depends, Query, Request
from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from nexus.platform.errors import InvalidCursor, NotPermitted, OrganizationRequired
from nexus.platform.permissions import MATRIX, Assignment, Role, Scope, scope_of
from nexus.platform.uow import Actor

# ---- forms that several modules use
Email = Annotated[
    str,
    Field(
        pattern=r"^[^@\s\x00-\x1f]+@[^@\s\x00-\x1f]+\.[^@\s\x00-\x1f]+$",
        max_length=254,
        json_schema_extra={"format": "email"},
    ),
    AfterValidator(str.lower),
]
KnownEmail = Annotated[str, Field(json_schema_extra={"format": "email"})]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class Membership(BaseModel):
    id: UUID
    org_id: UUID
    user_id: UUID
    email: KnownEmail
    display_name: str
    team_id: UUID | None = None
    role: Role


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


def needs(permission: str) -> dict[str, Any]:
    """Every endpoint names its permission. The gateway refuses a request to one that does not."""
    if permission not in MATRIX and permission not in ("public", "self"):
        raise ValueError(f"unknown permission {permission}")
    return {"x-permission": permission}


@dataclass(frozen=True, slots=True)
class Client:
    address: str | None
    user_agent: str | None


def client_of(request: Request) -> Client:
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
    assignments: tuple[Assignment, ...] = ()

    def scope(self, permission: str) -> Scope:
        return scope_of(permission, self.assignments, super_admin=self.is_super_admin)

    def require(self, permission: str, team: UUID | None) -> None:
        """For an object that was found. The gateway checked only that the permission holds somewhere."""
        if not self.scope(permission).covers(team):
            raise NotPermitted(
                "Your role does not cover this team" if team else "This needs a role in the organization"
            )

    @property
    def organization(self) -> UUID:
        if self.org_id is None:
            raise OrganizationRequired
        return self.org_id

    def actor(self, client: Client | None = None) -> Actor:
        address = client.address if client else None
        return Actor("USER", str(self.user_id), self.org_id, self.user_id, address)


def _principal(request: Request) -> Principal:
    principal: Principal = request.state.principal
    return principal


FromClient = Annotated[Client, Depends(client_of)]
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
