"""Who may do what: the matrix of the API guide, section 3. A permission that is not listed is refused."""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

Role = Literal["ORG_ADMIN", "TEAM_MANAGER", "ML_ENGINEER", "VIEWER"]
ROLES: tuple[Role, ...] = ("ORG_ADMIN", "TEAM_MANAGER", "ML_ENGINEER", "VIEWER")

# One letter per role, in the order above. O: whole organization, T: own teams, S: own objects only.
MATRIX: dict[str, str] = {
    "org:read": "OOOO",
    "org:update": "O---",
    "team:create": "O---",
    "quota:manage": "O---",
    "team:update": "OT--",
    "member:manage": "OT--",
    "apikey:manage": "OSSS",
    "secret:manage": "OT--",
    "audit:read": "O---",
    "budget:manage": "O---",
    "node:read": "OOOO",
    "metrics:read": "OOOO",
    "job:create": "OTT-",
    "job:read": "OTTT",
    "log:read": "OTTT",
    "job:control": "OTS-",
    "queue:read": "OOOO",
    "queue:manage": "OT--",
    "policy:read": "OOOO",
    "intelligence:read": "OOOO",
    "dataset:read": "OTTT",
    "model:read": "OTTT",
    "checkpoint:read": "OTTT",
    "dataset:write": "OTT-",
    "model:write": "OTT-",
    "checkpoint:manage": "OTT-",
    "model:promote": "OT--",
    "incident:read": "OTTT",
    "incident:manage": "OT--",
    "cost:read": "OTS-",
    # Super Admins only
    "org:create": "----",
    "node:manage": "----",
    "policy:manage": "----",
    "intelligence:manage": "----",
    "cost:manage": "----",
    "platform:manage": "----",
}


@dataclass(frozen=True, slots=True)
class Scope:
    """Where a permission holds."""

    everywhere: bool = False
    teams: frozenset[UUID] = frozenset()
    own: bool = False

    def __bool__(self) -> bool:
        return self.everywhere or bool(self.teams) or self.own

    def covers(self, team: UUID | None) -> bool:
        """None stands for the organization itself."""
        return self.everywhere or team in self.teams


@dataclass(frozen=True, slots=True)
class Assignment:
    role: Role
    team_id: UUID | None  # None: the role holds in the whole organization


def scope_of(permission: str, assignments: Iterable[Assignment], *, super_admin: bool = False) -> Scope:
    if permission not in MATRIX:
        return Scope()
    if super_admin:
        return Scope(everywhere=True)
    everywhere, own, teams = False, False, set()
    for a in assignments:
        reach = MATRIX[permission][ROLES.index(a.role)]
        if reach == "O" or (reach == "T" and a.team_id is None):
            everywhere = True
        elif reach == "T" and a.team_id is not None:
            teams.add(a.team_id)
        elif reach == "S":
            own = True
    return Scope(everywhere, frozenset(teams), own)
