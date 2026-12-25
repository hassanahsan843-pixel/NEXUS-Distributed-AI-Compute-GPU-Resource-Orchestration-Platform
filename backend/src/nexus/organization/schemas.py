"""Bodies of the endpoints. The contract is docs/api/openapi.yaml."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints

from nexus.platform.http import Email, Input, KnownEmail, Membership
from nexus.platform.permissions import Role

Name = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=2, max_length=80, pattern=r"^[^\x00-\x1f]+$"),
]
Slug = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{1,40}$")]
Weight = Annotated[float, Field(ge=0.001, le=1000)]


class OrganizationCreate(Input):
    name: Name
    slug: Slug
    fair_share_weight: Weight = 1


class OrganizationUpdate(Input):
    name: Name | None = None
    status: Literal["ACTIVE", "SUSPENDED"] | None = None
    fair_share_weight: Weight | None = None


class Organization(BaseModel):
    id: UUID
    name: str
    slug: str
    status: Literal["ACTIVE", "SUSPENDED", "DELETED"]
    fair_share_weight: float
    created_at: datetime


class TeamCreate(Input):
    name: Name
    fair_share_weight: Weight = 1


class TeamUpdate(Input):
    name: Name | None = None
    fair_share_weight: Weight | None = None


class Team(BaseModel):
    id: UUID
    org_id: UUID
    name: str
    fair_share_weight: float
    created_at: datetime


class MembershipUpdate(Input):
    role: Role


class InvitationCreate(Input):
    email: Email
    role: Role
    team_id: UUID | None = None


class Invitation(BaseModel):
    id: UUID
    email: KnownEmail
    role: Role
    team_id: UUID | None = None
    expires_at: datetime


class InvitationCreated(Invitation):
    token: str | None = None


class InvitationAccept(Input):
    token: Annotated[str, Field(max_length=200)]


class AuditLog(BaseModel):
    id: UUID
    actor_type: str
    actor_id: str
    action: str
    target_type: str | None = None
    target_id: str | None = None
    outcome: Literal["SUCCESS", "DENIED", "ERROR"]
    trace_id: str | None = None
    created_at: datetime


class OrganizationPage(BaseModel):
    items: list[Organization]
    next_cursor: str | None = None


class TeamPage(BaseModel):
    items: list[Team]
    next_cursor: str | None = None


class MemberPage(BaseModel):
    items: list[Membership]
    next_cursor: str | None = None


class InvitationPage(BaseModel):
    items: list[Invitation]
    next_cursor: str | None = None


class AuditPage(BaseModel):
    items: list[AuditLog]
    next_cursor: str | None = None
