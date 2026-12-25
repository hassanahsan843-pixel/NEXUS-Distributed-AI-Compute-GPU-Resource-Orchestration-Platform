"""Bodies of the endpoints. The contract is docs/api/openapi.yaml."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field, StringConstraints

from nexus.platform.http import Email, Input, KnownEmail, Membership

NewPassword = Annotated[str, Field(min_length=12, max_length=128)]
OldPassword = Annotated[str, Field(max_length=128)]


class RegisterRequest(Input):
    email: Email
    password: NewPassword
    display_name: Annotated[str, Field(min_length=1, max_length=80, pattern=r"^[^\x00-\x1f]+$")]


class LoginRequest(Input):
    email: Email
    password: OldPassword
    org_id: UUID | None = None


class RefreshRequest(Input):
    org_id: UUID | None = None


class PasswordChange(Input):
    current_password: OldPassword
    new_password: NewPassword


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["Bearer"]
    expires_in: int


class User(BaseModel):
    id: UUID
    email: KnownEmail
    display_name: str
    status: Literal["PENDING", "ACTIVE", "DISABLED"]
    is_super_admin: bool
    created_at: datetime


class OrganizationName(BaseModel):
    id: UUID
    name: str
    slug: str


class Me(BaseModel):
    user: User
    org_id: UUID | None = None
    organizations: list[OrganizationName]
    memberships: list[Membership]
    permissions: list[str]


class Session(BaseModel):
    id: UUID
    user_agent: str | None = None
    created_at: datetime
    expires_at: datetime
    current: bool


class SessionPage(BaseModel):
    items: list[Session]
    next_cursor: str | None = None


class ApiKeyCreate(Input):
    name: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=80, pattern=r"^[^\x00-\x1f]+$"),
    ]
    scopes: Annotated[list[Annotated[str, Field(max_length=40)]], Field(min_length=1, max_length=50)]
    expires_at: AwareDatetime | None = None


class ApiKey(BaseModel):
    id: UUID
    user_id: UUID
    name: str
    prefix: str
    scopes: list[str]
    expires_at: datetime | None = None
    last_used_at: datetime | None = None
    created_at: datetime


class ApiKeyCreated(BaseModel):
    key: ApiKey
    secret: str | None = None


class ApiKeyPage(BaseModel):
    items: list[ApiKey]
    next_cursor: str | None = None
