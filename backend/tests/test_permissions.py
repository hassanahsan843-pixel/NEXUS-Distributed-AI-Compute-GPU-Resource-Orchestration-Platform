"""TC-UNI-05: the matrix in the code is the one of the API guide, and it decides as the guide describes."""

import re
from pathlib import Path
from uuid import uuid4

import pytest

from nexus.platform.permissions import MATRIX, ROLES, Assignment, Role, Scope, scope_of

GUIDE = Path(__file__).parents[2] / "docs/api/api-guide.md"


def documented() -> dict[str, str]:
    text = GUIDE.read_text(encoding="utf-8")
    section = text[text.index("## 3. Permission matrix") : text.index("## 4. Errors")]
    header, *rows = [
        [cell.strip() for cell in line.strip("|").split("|")]
        for line in section.splitlines()
        if line.startswith("|") and not line.startswith("|---")
    ]
    assert header[1:] == ["Org Admin", "Team Manager", "ML Engineer", "Viewer"]
    return {name: "".join(row[1:]).replace("–", "-") for row in rows for name in re.split(r",\s*", row[0])}  # noqa: RUF001


def test_the_matrix_is_the_documented_one() -> None:
    assert documented() == MATRIX


TEAM, OTHER = uuid4(), uuid4()


@pytest.mark.parametrize(
    ("permission", "role", "team", "expected"),
    [
        ("job:read", "ORG_ADMIN", None, Scope(everywhere=True)),
        ("job:read", "VIEWER", None, Scope(everywhere=True)),  # a viewer of the whole organization
        ("job:read", "VIEWER", TEAM, Scope(teams=frozenset({TEAM}))),
        ("job:control", "ML_ENGINEER", TEAM, Scope(own=True)),
        ("member:manage", "TEAM_MANAGER", TEAM, Scope(teams=frozenset({TEAM}))),
        ("member:manage", "ML_ENGINEER", TEAM, Scope()),
        ("org:create", "ORG_ADMIN", None, Scope()),
        ("unknown", "ORG_ADMIN", None, Scope()),
    ],
)
def test_where_a_role_holds(permission: str, role: Role, team: None, expected: Scope) -> None:
    assert scope_of(permission, [Assignment(role, team)]) == expected
    assert bool(expected) == (expected != Scope())


def test_a_scope_covers_only_its_teams() -> None:
    scope = scope_of("member:manage", [Assignment("TEAM_MANAGER", TEAM), Assignment("VIEWER", OTHER)])
    assert [scope.covers(t) for t in (TEAM, OTHER, None)] == [True, False, False]
    assert not scope_of("job:control", [Assignment("ML_ENGINEER", TEAM)]).covers(TEAM)  # only own jobs


def test_a_super_admin_may_do_everything_that_exists() -> None:
    assert all(scope_of(p, [], super_admin=True).covers(None) for p in MATRIX)
    assert not scope_of("unknown", [], super_admin=True)
    assert not any(scope_of(p, []) for p in MATRIX)
    assert {len(reach) for reach in MATRIX.values()} == {len(ROLES)}
