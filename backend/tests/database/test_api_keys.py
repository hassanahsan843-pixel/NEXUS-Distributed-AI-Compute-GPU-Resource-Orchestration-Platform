"""TC-SEC-05: scopes, expiry, revocation, and no usable key in the database."""

import logging
from typing import Any
from uuid import UUID

import asyncpg
import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.identity.domain import ApiKey
from nexus.platform.housekeeping import housekeeping

from .conftest import A, B, Connect, Person

DENIED = (403, "NOT_PERMITTED")
INVALID = (401, "NOT_AUTHENTICATED")


async def make(client: httpx.AsyncClient, *scopes: str, **more: Any) -> dict[str, Any]:
    response = await client.post("/api-keys", json={"name": "script", "scopes": list(scopes)} | more)
    assert response.status_code == 201, response.text
    assert response.headers["Cache-Control"] == "no-store"
    found: dict[str, Any] = response.json()
    return found


def script(browser: Connect, made: dict[str, Any]) -> httpx.AsyncClient:
    client = browser()
    client.headers["X-API-Key"] = made["secret"]
    return client


def outcome(response: httpx.Response) -> tuple[int, str | None]:
    return response.status_code, response.json().get("code") if response.content else None


async def test_a_key_does_only_what_its_scopes_say(
    person: Person, browser: Connect, owner: asyncpg.Connection
) -> None:
    admin = await person("admin@example.test", "ORG_ADMIN")
    made = await make(admin, "org:read", "team:create", "org:read")
    assert made["key"]["scopes"] == ["org:read", "team:create"]
    key = script(browser, made)
    assert (await key.get("/teams")).json()["items"][0]["org_id"] == A
    assert (await key.post("/teams", json={"name": "vision"})).status_code == 201
    assert outcome(await key.get("/audit-logs")) == (403, "SCOPE_MISSING")  # the owner may
    assert outcome(await key.get("/api-keys")) == (403, "SCOPE_MISSING")
    me = (await key.get("/me")).json()
    assert (me["org_id"], me["permissions"]) == (A, ["org:read", "team:create"])
    for method, path, body in (
        ("POST", "/auth/logout", None),
        ("GET", "/me/sessions", None),
        ("POST", "/me/password", {"current_password": "x", "new_password": "x" * 12}),
        ("POST", "/invitations/accept", {"token": "x"}),
    ):
        assert outcome(await key.request(method, path, json=body)) == DENIED, path
    assert outcome(await key.get("/teams", headers={"X-Org-Id": B})) == DENIED
    # The audit log names the key, not only its owner.
    row = await owner.fetchrow(
        "SELECT actor_type, actor_id FROM nexus.audit_logs WHERE action = 'team.create'"
    )
    assert row is not None
    assert tuple(row) == ("API_KEY", made["key"]["id"])


async def test_a_key_never_has_more_rights_than_its_owner(
    person: Person, browser: Connect, owner: asyncpg.Connection
) -> None:
    admin = await person("admin@example.test", "ORG_ADMIN")
    viewer = await person("viewer@example.test", "VIEWER")
    for scope in ("team:create", "org:create", "unknown", "apikey:manage"):
        response = await viewer.post("/api-keys", json={"name": "x", "scopes": [scope]})
        assert (response.status_code, response.json()["errors"][0]["field"]) == (422, "scopes")
    # The role of the owner is lowered later: the key loses the right at once.
    second = await person("second@example.test", "ORG_ADMIN")
    key = script(browser, await make(second, "org:read", "team:create"))
    member = (await second.get("/me")).json()["memberships"][0]["id"]
    assert (await admin.patch(f"/members/{member}", json={"role": "VIEWER"})).status_code == 200
    assert outcome(await key.post("/teams", json={"name": "vision"})) == DENIED
    assert (await key.get("/teams")).status_code == 200
    # Removed, then invited again: the old key stays dead.
    assert (await admin.delete(f"/members/{member}")).status_code == 204
    assert outcome(await key.get("/teams")) == INVALID
    await owner.execute(
        "INSERT INTO nexus.memberships (org_id, user_id, role_id)"
        " SELECT $1, id, 'ORG_ADMIN' FROM nexus.users WHERE email = 'second@example.test'",
        UUID(A),
    )
    assert outcome(await key.get("/teams")) == INVALID


async def test_leaving_one_of_two_places_keeps_the_keys(
    person: Person, browser: Connect, owner: asyncpg.Connection
) -> None:
    admin = await person("admin@example.test", "ORG_ADMIN")
    member = await person("two@example.test", "VIEWER")
    await owner.execute(
        "INSERT INTO nexus.memberships (org_id, user_id, team_id, role_id)"
        " SELECT $1, u.id, t.id, 'ML_ENGINEER' FROM nexus.users u, nexus.teams t"
        " WHERE u.email = 'two@example.test' AND t.org_id = $1",
        UUID(A),
    )
    key = script(browser, await make(member, "org:read"))
    first = (await member.get("/me")).json()["memberships"][0]["id"]
    assert (await admin.delete(f"/members/{first}")).status_code == 204
    assert (await key.get("/teams")).status_code == 200


async def test_keys_end(
    person: Person, browser: Connect, owner: asyncpg.Connection, worker_engine: AsyncEngine
) -> None:
    admin = await person("admin@example.test", "ORG_ADMIN")
    expiring = await make(admin, "org:read", expires_at="2099-01-01T00:00:00Z")
    revoked, good = await make(admin, "org:read"), await make(admin, "org:read")
    assert (await script(browser, expiring).get("/teams")).status_code == 200
    await owner.execute(
        "UPDATE nexus.api_keys SET expires_at = now() WHERE id = $1", UUID(expiring["key"]["id"])
    )
    path = f"/api-keys/{revoked['key']['id']}"
    assert [(await admin.delete(path)).status_code for _ in range(2)] == [204, 404]
    for made in (expiring, revoked):
        assert outcome(await script(browser, made).get("/teams")) == INVALID
    # The right name with a wrong secret, and values that are no key at all.
    wrong = good["secret"][:-1] + ("0" if good["secret"][-1] != "0" else "1")
    for value in (wrong, good["key"]["prefix"], "x", good["secret"] + "0"):
        assert outcome(await browser().get("/teams", headers={"X-API-Key": value})) == INVALID
    for column, value in (("status", "DISABLED"), ("status", "PENDING")):
        await owner.execute(f"UPDATE nexus.users SET {column} = $1 WHERE email = 'admin@example.test'", value)
        assert (await script(browser, good).get("/teams")).status_code in (401, 403)
    await owner.execute("UPDATE nexus.users SET status = 'ACTIVE'")
    assert (await script(browser, good).get("/teams")).status_code == 200
    await owner.execute("UPDATE nexus.organizations SET status = 'SUSPENDED' WHERE id = $1", UUID(A))
    assert outcome(await script(browser, good).get("/teams")) == INVALID
    old = await admin.post(
        "/api-keys", json={"name": "x", "scopes": ["org:read"], "expires_at": "2020-01-01T00:00:00Z"}
    )
    assert old.status_code in (401, 422)
    await owner.execute(
        "UPDATE nexus.api_keys SET revoked_at = now() - interval '31 days' WHERE revoked_at IS NOT NULL"
    )
    await housekeeping(worker_engine)
    assert (
        await owner.fetchval(
            "SELECT count(*) FROM nexus.api_keys WHERE org_id = $1 AND name = 'script'", UUID(A)
        )
        == 2
    )


async def test_an_expiry_in_the_past_is_refused(person: Person) -> None:
    admin = await person("admin@example.test", "ORG_ADMIN")
    for expiry in ("2020-01-01T00:00:00Z", "2099-01-01T00:00:00"):  # past, and without a time zone
        body = {"name": "x", "scopes": ["org:read"], "expires_at": expiry}
        response = await admin.post("/api-keys", json=body)
        assert (response.status_code, response.json()["errors"][0]["field"]) == (422, "expires_at")


async def test_members_see_and_revoke_only_their_own_keys(person: Person) -> None:
    admin = await person("admin@example.test", "ORG_ADMIN")
    viewer = await person("viewer@example.test", "VIEWER")
    boss, own = await make(admin, "org:read"), await make(viewer, "org:read")

    async def listed(client: httpx.AsyncClient) -> set[str]:
        return {k["id"] for k in (await client.get("/api-keys")).json()["items"]}

    assert await listed(viewer) == {own["key"]["id"]}
    assert {boss["key"]["id"], own["key"]["id"]} <= await listed(admin)
    assert outcome(await viewer.delete(f"/api-keys/{boss['key']['id']}")) == (404, "NOT_FOUND")
    assert (await admin.delete(f"/api-keys/{own['key']['id']}")).status_code == 204
    assert await listed(viewer) == set()


async def test_no_usable_key_is_stored_or_logged(
    person: Person, browser: Connect, owner: asyncpg.Connection, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    admin = await person("admin@example.test", "ORG_ADMIN")
    body, headers = {"name": "script", "scopes": ["org:read"]}, {"Idempotency-Key": "first-request"}
    first, again = [(await admin.post("/api-keys", json=body, headers=headers)).json() for _ in range(2)]
    value = first.pop("secret")
    assert again == first  # the same key, without its secret
    assert (await browser().get("/teams", headers={"X-API-Key": value})).status_code == 200
    key = ApiKey.parse(value)
    assert key is not None
    assert (key.prefix, key.secret in repr(key)) == (first["key"]["prefix"], False)
    tables = await owner.fetch("SELECT tablename FROM pg_tables WHERE schemaname = 'nexus'")
    stored = ""
    for (table,) in tables:
        stored += "".join(r[0] for r in await owner.fetch(f"SELECT to_jsonb(t)::text FROM nexus.{table} t"))
    assert key.prefix in stored  # the search looks at the right rows
    assert key.secret not in stored
    assert key.secret not in caplog.text


async def test_the_last_use_is_visible(person: Person, browser: Connect, owner: asyncpg.Connection) -> None:
    admin = await person("admin@example.test", "ORG_ADMIN")
    made = await make(admin, "org:read")
    key = script(browser, made)

    async def last_use() -> str | None:
        items = (await admin.get("/api-keys")).json()["items"]
        found: str | None = next(k for k in items if k["id"] == made["key"]["id"]).get("last_used_at")
        return found

    assert await last_use() is None
    await key.get("/teams")
    first = await last_use()
    await key.get("/teams")
    assert first is not None
    assert await last_use() == first  # written once a minute at most
    await owner.execute("UPDATE nexus.api_keys SET last_used_at = now() - interval '2 minutes'")
    await key.get("/teams")
    assert await last_use() != first


async def test_a_key_of_a_super_admin_stays_in_its_organization(person: Person, browser: Connect) -> None:
    root = await person("root@example.test", admin=True)
    root.headers["X-Org-Id"] = B
    key = script(browser, await make(root, "org:read"))
    assert (await key.get("/teams")).json()["items"][0]["org_id"] == B
    assert outcome(await key.get("/teams", headers={"X-Org-Id": A})) == DENIED
    assert outcome(await key.get(f"/organizations/{A}")) == (404, "NOT_FOUND")
    assert [o["id"] for o in (await key.get("/organizations")).json()["items"]] == [B]
