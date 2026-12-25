"""TC-INT-02, TC-SEC-01, TC-SEC-03 and the permission matrix, over HTTP with PostgreSQL and Redis."""

import asyncio
import re
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from test_gateway import BODIES
from test_permissions import documented

from nexus.identity.tokens import Claims, Tokens
from nexus.platform.housekeeping import housekeeping
from nexus.platform.permissions import ROLES

from .conftest import A, B, Connect

Person = Callable[..., Awaitable[httpx.AsyncClient]]
OPERATIONS = {"get", "post", "patch", "delete", "put"}


@pytest.fixture
def person(browser: Connect, owner: asyncpg.Connection) -> Person:
    """Somebody who is logged in: with a role in an organization, with none, or as a Super Admin."""

    async def create(
        email: str, role: str | None = None, org: str = A, team: UUID | None = None, admin: bool = False
    ) -> httpx.AsyncClient:
        user = await owner.fetchval(
            "INSERT INTO nexus.users (email, display_name, is_super_admin) VALUES ($1, 'x', $2) RETURNING id",
            email,
            admin,
        )
        if role:
            await owner.execute(
                "INSERT INTO nexus.memberships (org_id, user_id, team_id, role_id) VALUES ($1, $2, $3, $4)",
                org,
                user,
                team,
                role,
            )
        session = await owner.fetchval(
            "INSERT INTO nexus.sessions (user_id, refresh_hash, family_hash, expires_at)"
            " VALUES ($1, uuid_send($2), uuid_send($2), now() + interval '1 hour') RETURNING id", user, uuid4()
        )  # fmt: skip
        client = browser()
        token = Tokens("1" * 64).issue(Claims(user, session, UUID(org) if role else None))
        client.headers["Authorization"] = f"Bearer {token}"
        return client

    return create


@pytest.fixture
async def team(api_engine: AsyncEngine, owner: asyncpg.Connection) -> UUID:
    """The team of organization A."""
    found: UUID = await owner.fetchval("SELECT id FROM nexus.teams WHERE org_id = $1", UUID(A))
    return found


async def member_of(client: httpx.AsyncClient) -> str:
    return str((await client.get("/me")).json()["memberships"][0]["id"])


def outcome(response: httpx.Response) -> tuple[int, str | None]:
    body = response.json() if response.content else {}
    return response.status_code, body.get("code")


async def endpoints(client: httpx.AsyncClient) -> list[tuple[str, str, dict[str, Any]]]:
    transport: Any = client._transport
    paths = transport.app.openapi()["paths"].items()
    return [
        (m, p, o) for p, item in paths if p.startswith("/api/v1") for m, o in item.items() if m in OPERATIONS
    ]


async def test_every_role_at_every_endpoint(person: Person, owner: asyncpg.Connection, team: UUID) -> None:
    matrix = documented()
    checked = refused = 0
    for number, role in enumerate((*ROLES, "SUPER_ADMIN")):
        admin = role == "SUPER_ADMIN"
        where = None if role in ("ORG_ADMIN", "SUPER_ADMIN") else team
        client = await person(
            f"{role.lower()}@example.test", None if admin else role, team=where, admin=admin
        )
        if admin:
            client.headers["X-Org-Id"] = A
        for method, path, operation in await endpoints(client):
            permission = operation["x-permission"]
            if permission in ("public", "self"):
                continue
            body = BODIES.get(operation["operationId"])
            if operation["operationId"] == "createInvitation":
                body = {**(body or {}), "team_id": str(team)}
            address = re.sub(r"\{\w+\}", str(uuid4()), path).removeprefix("/api/v1")
            response = await client.request(method, address, json=body)
            allowed = admin or matrix[permission][number] != "-"
            assert (response.status_code == 403) == (not allowed), (role, method, path, response.text)
            assert response.status_code < 500
            if "{" not in path and allowed:
                # The second role that creates something finds the name in use.
                assert outcome(response) in ((200, None), (201, None), (409, "NAME_TAKEN")), (role, path)
            checked += 1
            refused += not allowed
    assert (checked, refused) == (70, 25)
    assert (
        await owner.fetchval("SELECT count(*) FROM nexus.audit_logs WHERE action = 'access.denied'")
        == refused
    )


async def test_ids_of_another_organization_do_not_exist(person: Person, owner: asyncpg.Connection) -> None:
    """TC-SEC-01. A new parameter without an entry here fails the test."""
    foreign = {"org_id": B}
    for name, table in (
        ("team_id", "teams"),
        ("membership_id", "memberships"),
        ("invitation_id", "invitations"),
    ):
        foreign[name] = str(await owner.fetchval(f"SELECT id FROM nexus.{table} WHERE org_id = $1", UUID(B)))
    foreign["session_id"] = str(
        await owner.fetchval(
            "SELECT s.id FROM nexus.sessions s JOIN nexus.users u ON u.id = user_id WHERE email LIKE 'b@%'"
        )
    )
    await owner.execute("UPDATE nexus.invitations SET expires_at = now() + interval '1 day'")
    await owner.execute("UPDATE nexus.sessions SET expires_at = now() + interval '1 day'")

    async def rows() -> list[str]:
        tables = ("organizations", "teams", "memberships", "invitations", "sessions")
        found = []
        for table in tables:
            condition = "id" if table == "organizations" else "org_id"
            where = "" if table == "sessions" else f"WHERE {condition} = '{B}'"
            found += [
                r[0] for r in await owner.fetch(f"SELECT t::text FROM nexus.{table} t {where} ORDER BY 1")
            ]
        return found

    client = await person("root@example.test", "ORG_ADMIN")
    before, checked = await rows(), 0
    for method, path, operation in await endpoints(client):
        if "{" in path:
            address = re.sub(r"\{(\w+)\}", lambda m: foreign[m[1]], path).removeprefix("/api/v1")
            response = await client.request(method, address, json=BODIES.get(operation["operationId"]))
            assert outcome(response) == (404, "NOT_FOUND"), (method, path)
            checked += 1
    assert checked == 7
    assert await rows() == before
    invite = await client.post(
        "/invitations", json=BODIES["createInvitation"] | {"team_id": foreign["team_id"]}
    )
    assert invite.json()["errors"][0]["field"] == "team_id"
    for path in ("/organizations", "/teams", "/members", "/invitations", "/audit-logs"):
        assert B not in (await client.get(path)).text


async def test_from_a_new_organization_to_a_working_team(
    browser: Connect, person: Person, owner: asyncpg.Connection
) -> None:
    root = await person("root@example.test", admin=True)
    made = await root.post("/organizations", json={"name": " Cirrus Lab ", "slug": "cirrus"})
    assert made.status_code == 201, made.text
    org = made.json()["id"]
    assert (made.json()["name"], made.json()["fair_share_weight"]) == ("Cirrus Lab", 1)
    assert outcome(await root.get("/teams")) == (400, "ORGANIZATION_REQUIRED")
    root.headers["X-Org-Id"] = org
    invited = await root.post("/invitations", json={"email": "Eve@Example.test", "role": "ORG_ADMIN"})
    assert invited.headers["Cache-Control"] == "no-store"
    token = invited.json()["token"]
    eve, mallory = await person("eve@example.test"), await person("mallory@example.test")
    accept = {"token": token}
    refused = await mallory.post("/invitations/accept", json=accept)  # the token alone is not enough
    assert (refused.status_code, refused.json()["errors"][0]["code"]) == (422, "INVITATION_INVALID")
    joined = await eve.post("/invitations/accept", json=accept)
    assert joined.status_code == 200, joined.text
    assert (joined.json()["org_id"], joined.json()["role"]) == (org, "ORG_ADMIN")
    assert (await eve.post("/invitations/accept", json=accept)).status_code == 422
    assert await owner.fetchval("SELECT count(*) FROM nexus.memberships WHERE org_id = $1", UUID(org)) == 1

    user = await owner.fetchval("SELECT id FROM nexus.users WHERE email = 'eve@example.test'")
    session = await owner.fetchval("SELECT id FROM nexus.sessions WHERE user_id = $1", user)
    eve.headers["Authorization"] = f"Bearer {Tokens('1' * 64).issue(Claims(user, session, UUID(org)))}"
    assert "team:create" in (await eve.get("/me")).json()["permissions"]
    team = (await eve.post("/teams", json={"name": "vision"})).json()
    assert team["org_id"] == org
    queue = await owner.fetchrow(
        "SELECT name, org_id::text FROM nexus.queues WHERE team_id = $1", UUID(team["id"])
    )
    assert queue is not None
    assert tuple(queue) == ("vision", org)
    assert [m["email"] for m in (await eve.get("/members")).json()["items"]] == ["eve@example.test"]
    actions = await owner.fetch(
        "SELECT action FROM nexus.audit_logs WHERE org_id = $1 AND action <> 'org.access' ORDER BY id",
        UUID(org),
    )
    assert [r["action"] for r in actions] == ["org.create", "member.invite", "member.join", "team.create"]


async def test_invitations_end(
    person: Person, owner: asyncpg.Connection, team: UUID, worker_engine: AsyncEngine
) -> None:
    admin = await person("root@example.test", "ORG_ADMIN")
    eve = await person("eve@example.test")

    async def invite(**more: Any) -> dict[str, Any]:
        response = await admin.post(
            "/invitations", json={"email": "eve@example.test", "role": "VIEWER"} | more
        )
        assert response.status_code == 201, response.text
        found: dict[str, Any] = response.json()
        return found

    async def accept(token: str) -> int:
        return (await eve.post("/invitations/accept", json={"token": token})).status_code

    old, withdrawn, suspended, good = [await invite() for _ in range(4)]
    await owner.execute("UPDATE nexus.invitations SET expires_at = now() WHERE id = $1", UUID(old["id"]))
    assert (await admin.delete(f"/invitations/{withdrawn['id']}")).status_code == 204
    assert (await admin.delete(f"/invitations/{withdrawn['id']}")).status_code == 404
    assert [i["id"] for i in (await admin.get("/invitations")).json()["items"]] == [
        suspended["id"],
        good["id"],
    ]
    assert "token" not in (await admin.get("/invitations")).text
    assert [await accept(i["token"]) for i in (old, withdrawn)] == [422, 422]
    await owner.execute("UPDATE nexus.organizations SET status = 'SUSPENDED' WHERE id = $1", UUID(A))
    assert await accept(suspended["token"]) == 422
    await owner.execute("UPDATE nexus.organizations SET status = 'ACTIVE' WHERE id = $1", UUID(A))
    # Ten at the same moment: one membership.
    codes = await asyncio.gather(*(accept(good["token"]) for _ in range(10)))
    assert sorted(codes) == [200] + [422] * 9
    assert await accept(suspended["token"]) == 409  # a member already
    assert (
        await accept((await invite(role="ML_ENGINEER", team_id=str(team)))["token"]) == 200
    )  # in a team too
    await owner.execute("UPDATE nexus.invitations SET expires_at = now() - interval '31 days'")
    await housekeeping(worker_engine)
    assert await owner.fetchval("SELECT count(*) FROM nexus.invitations") == 0


async def test_a_team_manager_stays_inside_the_team(
    person: Person, owner: asyncpg.Connection, team: UUID
) -> None:
    other = await owner.fetchval(
        "INSERT INTO nexus.teams (org_id, name) VALUES ($1, 'other') RETURNING id", UUID(A)
    )
    manager = await person("manager@example.test", "TEAM_MANAGER", team=team)
    admin = await person("root@example.test", "ORG_ADMIN")
    inside = await member_of(await person("in@example.test", "VIEWER", team=team))
    outside = await member_of(await person("out@example.test", "VIEWER", team=other))
    above = await member_of(await person("above@example.test", "VIEWER"))
    denied = (403, "NOT_PERMITTED")
    invitation = {"email": "new@example.test", "role": "ML_ENGINEER"}
    hidden = await admin.post("/invitations", json=invitation | {"team_id": str(other)})
    for request in (
        manager.post("/invitations", json=invitation | {"team_id": str(other)}),
        manager.post("/invitations", json={"email": "new@example.test", "role": "ORG_ADMIN"}),
        manager.delete(f"/invitations/{hidden.json()['id']}"),
        manager.patch(f"/members/{outside}", json={"role": "ML_ENGINEER"}),
        manager.delete(f"/members/{outside}"),
        manager.delete(f"/members/{above}"),
        manager.delete(f"/members/{await member_of(admin)}"),
        manager.patch(f"/teams/{other}", json={"name": "mine"}),
        manager.patch(f"/teams/{team}", json={"fair_share_weight": 900}),
        manager.patch(f"/members/{await member_of(manager)}", json={"role": "ML_ENGINEER"}),
        admin.patch(
            f"/members/{await member_of(manager)}", json={"role": "VIEWER"}
        ),  # allowed, checked below
    ):
        response = await request
        if response.request.headers["Authorization"] == admin.headers["Authorization"]:
            assert response.status_code == 200
        else:
            assert outcome(response) == denied, response.request.url
    # The change of role above holds at once, without a new login.
    assert outcome(await manager.patch(f"/members/{inside}", json={"role": "ML_ENGINEER"})) == denied
    await admin.patch(f"/members/{await member_of(manager)}", json={"role": "TEAM_MANAGER"})
    assert (await manager.patch(f"/members/{inside}", json={"role": "ML_ENGINEER"})).json()[
        "role"
    ] == "ML_ENGINEER"
    assert (await manager.patch(f"/teams/{team}", json={"name": "renamed"})).json()["name"] == "renamed"
    assert (await manager.post("/invitations", json=invitation | {"team_id": str(team)})).status_code == 201
    assert len((await manager.get("/invitations")).json()["items"]) == 1
    assert len((await admin.get("/invitations")).json()["items"]) == 2
    assert (await manager.delete(f"/members/{inside}")).status_code == 204


async def test_roles_fit_their_place_and_nobody_raises_himself(
    person: Person, owner: asyncpg.Connection, team: UUID
) -> None:
    admin = await person("root@example.test", "ORG_ADMIN")
    for body in (
        {"role": "ML_ENGINEER"},
        {"role": "ORG_ADMIN", "team_id": str(team)},
        {"role": "SUPER_ADMIN"},
    ):
        response = await admin.post("/invitations", json={"email": "x@example.test"} | body)
        assert (response.status_code, response.json()["errors"][0]["field"]) == (422, "role")
    viewer = await member_of(await person("viewer@example.test", "VIEWER"))
    assert (await admin.patch(f"/members/{viewer}", json={"role": "TEAM_MANAGER"})).status_code == 422
    own = f"/organizations/{A}"
    for change in ({"fair_share_weight": 900}, {"status": "SUSPENDED"}):
        assert outcome(await admin.patch(own, json=change)) == (403, "NOT_PERMITTED")
    assert (await admin.patch(own, json={"name": "New name"})).json()["name"] == "New name"
    assert (
        await owner.fetchval("SELECT fair_share_weight FROM nexus.organizations WHERE id = $1", UUID(A)) == 1
    )


async def test_an_organization_keeps_an_administrator(person: Person, owner: asyncpg.Connection) -> None:
    one, two = await person("one@example.test", "ORG_ADMIN"), await person("two@example.test", "ORG_ADMIN")
    first, second = await member_of(one), await member_of(two)
    # Both remove the other at the same moment: held back until both wait for the rows.
    async with owner.transaction():
        await owner.execute("SELECT id FROM nexus.memberships WHERE role_id = 'ORG_ADMIN' FOR UPDATE")
        both = asyncio.gather(one.delete(f"/members/{second}"), two.delete(f"/members/{first}"))
        waiting = (
            "SELECT count(*) FROM pg_stat_activity"
            " WHERE datname = current_database() AND wait_event_type = 'Lock'"
        )
        async with asyncio.timeout(10):
            while await owner.fetchval(waiting) < 2:
                await asyncio.sleep(0.02)
                await owner.execute("SELECT pg_stat_clear_snapshot()")  # else the first answer stays
    codes = [r.status_code for r in await both]
    assert sorted(codes) == [204, 409]
    left, member = (one, first) if codes[0] == 204 else (two, second)
    assert outcome(await left.delete(f"/members/{member}")) == (409, "INVALID_STATE")
    root = await person("root@example.test", admin=True)
    root.headers["X-Org-Id"] = A
    assert outcome(await root.patch(f"/members/{member}", json={"role": "VIEWER"})) == (409, "INVALID_STATE")


async def test_invitations_of_a_removed_administrator_are_void(person: Person) -> None:
    one, two = await person("one@example.test", "ORG_ADMIN"), await person("two@example.test", "ORG_ADMIN")
    back_door = (
        await two.post("/invitations", json={"email": "eve@example.test", "role": "ORG_ADMIN"})
    ).json()
    kept = (await one.post("/invitations", json={"email": "eve@example.test", "role": "VIEWER"})).json()
    assert (await one.delete(f"/members/{await member_of(two)}")).status_code == 204
    assert (await two.get("/members")).status_code == 401
    eve = await person("eve@example.test")
    assert (await eve.post("/invitations/accept", json={"token": back_door["token"]})).status_code == 422
    assert (await eve.post("/invitations/accept", json={"token": kept["token"]})).status_code == 200


async def test_a_repeated_request_changes_nothing_and_shows_no_secret(
    person: Person, owner: asyncpg.Connection
) -> None:
    admin = await person("root@example.test", "ORG_ADMIN")
    headers, body = {"Idempotency-Key": "first-request"}, {"email": "eve@example.test", "role": "VIEWER"}
    first, again = [(await admin.post("/invitations", json=body, headers=headers)).json() for _ in range(2)]
    token = first.pop("token")
    assert again == first
    for table in ("invitations", "idempotency_keys", "audit_logs", "outbox_events"):
        rows = "".join(r[0] for r in await owner.fetch(f"SELECT to_jsonb(t)::text FROM nexus.{table} t"))
        assert token not in rows
    teams = [await admin.post("/teams", json={"name": "vision"}, headers=headers) for _ in range(2)]
    assert teams[0].json() == teams[1].json()
    other = await admin.post("/teams", json={"name": "language"}, headers=headers)
    assert outcome(other) == (409, "IDEMPOTENCY_MISMATCH")


async def test_names_are_unique(person: Person, team: UUID) -> None:
    admin = await person("admin@example.test", "ORG_ADMIN")
    root = await person("root@example.test", admin=True)
    taken = (409, "NAME_TAKEN")
    assert outcome(await admin.post("/teams", json={"name": "team"})) == taken
    assert outcome(await admin.post("/teams", json={"name": "default"})) == taken  # a queue has this name
    assert (await admin.post("/teams", json={"name": "vision"})).status_code == 201
    assert outcome(await admin.patch(f"/teams/{team}", json={"name": "vision"})) == taken
    assert outcome(await root.post("/organizations", json={"name": "Org b", "slug": "x1"})) == taken
    assert outcome(await root.post("/organizations", json={"name": "Else", "slug": "org-b"})) == taken
    assert outcome(await admin.patch(f"/organizations/{A}", json={"name": "Org b"})) == taken
    for body in (
        {"name": "x"},
        {"name": "ok\x00"},
        {"name": "okay", "fair_share_weight": 0},
        {"name": "okay", "x": 1},
    ):
        assert (await admin.post("/teams", json=body)).status_code == 422


async def test_a_super_admin_leaves_a_trace_in_every_organization(
    person: Person, owner: asyncpg.Connection
) -> None:
    root = await person("root@example.test", admin=True)
    admin = await person("admin@example.test", "ORG_ADMIN")
    assert [o["id"] for o in (await root.get("/organizations")).json()["items"]] == [A, B]
    assert (await root.get("/teams", headers={"X-Org-Id": B})).json()["items"][0]["org_id"] == B
    assert (await root.get(f"/organizations/{B}")).status_code == 200
    assert (await root.patch(f"/organizations/{B}", json={"status": "SUSPENDED"})).json()[
        "status"
    ] == "SUSPENDED"
    for wrong in (str(uuid4()), "x"):
        assert (await root.get("/teams", headers={"X-Org-Id": wrong})).status_code == 404
    assert outcome(await admin.get("/teams", headers={"X-Org-Id": B})) == (403, "NOT_PERMITTED")
    rows = await owner.fetch(
        "SELECT action, detail->>'request' r FROM nexus.audit_logs WHERE org_id = $1 AND actor_id <> 'b' ORDER BY id",
        UUID(B),
    )
    assert [tuple(r) for r in rows] == [
        ("org.access", "GET /teams"),
        ("org.access", None),
        ("org.update", None),
    ]


async def test_the_audit_log_can_be_searched(person: Person, owner: asyncpg.Connection) -> None:
    admin = await person("admin@example.test", "ORG_ADMIN")
    for name in ("one", "two", "three"):
        await admin.post("/teams", json={"name": name})
    seen, cursor = [], ""
    while True:
        page = (await admin.get(f"/audit-logs?limit=2{cursor}")).json()
        seen += [e["action"] for e in page["items"]]
        if "next_cursor" not in page:
            break
        cursor = f"&cursor={page['next_cursor']}"
    assert seen == ["team.create"] * 3 + ["x"]  # newest first; the last one is from the fixture
    assert (await admin.get("/audit-logs?from=2099-01-01T00:00:00Z")).json()["items"] == []
    assert (await admin.get("/audit-logs?to=2020-01-01T00:00:00Z")).json()["items"] == []
    assert (
        len(
            (await admin.get("/audit-logs?from=2020-01-01T00:00:00Z&to=2099-01-01T00:00:00Z")).json()["items"]
        )
        == 4
    )
    assert (await admin.get("/audit-logs?from=yesterday")).status_code == 400
