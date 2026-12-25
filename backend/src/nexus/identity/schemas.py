"""Bodies of the endpoints. The contract is docs/api/openapi.yaml."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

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
NewPassword = Annotated[str, Field(min_length=12, max_length=128)]
OldPassword = Annotated[str, Field(max_length=128)]
Role = Literal["ORG_ADMIN", "TEAM_MANAGER", "ML_ENGINEER", "VIEWER"]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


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


class Membership(BaseModel):
    id: UUID
    user_id: UUID
    email: KnownEmail
    display_name: str
    team_id: UUID | None = None
    role: Role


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
