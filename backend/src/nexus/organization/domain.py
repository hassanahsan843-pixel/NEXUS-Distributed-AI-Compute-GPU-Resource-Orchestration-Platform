"""Rules for roles and invitations. No input or output."""

import hashlib
import secrets
from datetime import timedelta
from uuid import UUID

from nexus.platform.errors import ValidationFailed
from nexus.platform.permissions import Role

INVITATION_LIFE = timedelta(days=7)
IN_THE_ORGANIZATION: set[Role] = {"ORG_ADMIN", "VIEWER"}
IN_A_TEAM: set[Role] = {"TEAM_MANAGER", "ML_ENGINEER", "VIEWER"}


def check_role(role: Role, team: UUID | None) -> None:
    if role not in (IN_A_TEAM if team else IN_THE_ORGANIZATION):
        raise ValidationFailed("role", "This role needs a team" if team is None else "This role has no team")


def new_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()
