"""TC-SEC-02 and TC-SEC-17: without any filter in the query, the database returns no rows of another organization."""

import asyncpg
import pytest

from .conftest import A, B

# Tables without row-level security that the API role may read, because they hold nothing of a tenant.
PUBLIC = {"roles", "role_permissions", "job_transitions"}
FOREIGN = {  # how a row shows that it belongs to organization B; default: its org_id
    "organizations": f"id = '{B}'",
    "users": "email = 'b@example.test'",
    "gpus": "uuid = 'GPU-b'",
    "sessions": "true",  # only the own ones, and no user is set here
}
TABLES = """SELECT relname, relrowsecurity, relispartition,
    has_any_column_privilege('nexus_api', oid, 'SELECT') AS readable,
    has_any_column_privilege('nexus_api', oid, 'SELECT,INSERT,UPDATE') OR has_table_privilege('nexus_api', oid, 'DELETE,TRUNCATE') AS usable,
    EXISTS (SELECT FROM pg_policy WHERE polrelid = c.oid) AS has_policy
    FROM pg_class c WHERE relnamespace = 'nexus'::regnamespace AND relkind IN ('r', 'p', 'v', 'm', 'f')"""


async def be(connection: asyncpg.Connection, org: str, user: str = "") -> None:
    await connection.execute(
        "SELECT set_config('nexus.org_id', $1, false), set_config('nexus.user_id', $2, false)", org, user
    )


async def test_every_table_the_api_can_use_is_protected(owner: asyncpg.Connection) -> None:
    tables = await owner.fetch(TABLES)
    assert len(tables) > 24
    assert [t["relname"] for t in tables if t["relispartition"] and t["usable"]] == []
    open_tables = {
        t["relname"] for t in tables if t["usable"] and not (t["relrowsecurity"] and t["has_policy"])
    }
    assert open_tables == PUBLIC
    for table in PUBLIC:
        assert not await owner.fetchval(
            "SELECT has_any_column_privilege('nexus_api', $1, 'INSERT,UPDATE') OR has_table_privilege('nexus_api', $1, 'DELETE')",
            f"nexus.{table}",
        )


async def test_no_query_returns_rows_of_another_organization(
    owner: asyncpg.Connection, api: asyncpg.Connection
) -> None:
    readable = [
        t["relname"] for t in await owner.fetch(TABLES) if t["readable"] and t["relname"] not in PUBLIC
    ]
    assert len(readable) == 17
    for table in readable:
        foreign = f"SELECT count(*) FROM nexus.{table} WHERE {FOREIGN.get(table, f"org_id = '{B}'")}"
        assert await owner.fetchval(foreign) > 0, (
            f"{table}: the test has no foreign row, so it would prove nothing"
        )
        await be(api, "")
        rows = await api.fetchval(f"SELECT count(*) FROM nexus.{table}")
        assert rows == 0, f"{table}: visible without a tenant"
        await be(api, A)
        assert await api.fetchval(foreign) == 0, f"{table}: visible to another organization"
        if table != "sessions":
            assert await api.fetchval(f"SELECT count(*) FROM nexus.{table}") == 1, (
                f"{table}: own row is missing"
            )


async def test_shared_nodes_are_visible_and_cannot_be_changed(
    owner: asyncpg.Connection, api: asyncpg.Connection
) -> None:
    await owner.execute("UPDATE nexus.nodes SET org_id = NULL WHERE hostname = 'node-b'")
    await be(api, A)
    assert await api.fetchval("SELECT count(*) FROM nexus.nodes") == 2
    assert await api.fetchval("SELECT count(*) FROM nexus.gpus") == 2
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await api.execute("UPDATE nexus.nodes SET cordoned = true")


async def test_foreign_rows_cannot_be_written(owner: asyncpg.Connection, api: asyncpg.Connection) -> None:
    await be(api, A)
    assert await api.execute(f"UPDATE nexus.jobs SET name = 'taken' WHERE org_id = '{B}'") == "UPDATE 0"
    assert await api.execute(f"DELETE FROM nexus.memberships WHERE org_id = '{B}'") == "DELETE 0"
    for command in (
        f"INSERT INTO nexus.teams (org_id, name) VALUES ('{B}', 'x')",
        f"UPDATE nexus.teams SET org_id = '{B}'",
        f"INSERT INTO nexus.audit_logs (org_id, actor_type, actor_id, action, outcome) VALUES ('{B}', 'USER', 'x', 'x', 'SUCCESS')",
        "INSERT INTO nexus.outbox_events (topic, partition_key, type, payload) VALUES ('t', 'k', 'x', '{}')",
    ):
        with pytest.raises(asyncpg.InsufficientPrivilegeError, match="row-level security"):
            await api.execute(command)
    assert await owner.fetchval(f"SELECT name FROM nexus.jobs WHERE org_id = '{B}'") == "job"
    # A job of A cannot point to a queue of B, even though checks of foreign keys ignore the policies.
    queue = await owner.fetchval(f"SELECT id FROM nexus.queues WHERE org_id = '{B}'")
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        await api.execute("UPDATE nexus.jobs SET queue_id = $1", queue)


async def test_a_person_sees_and_changes_only_the_own_account(
    owner: asyncpg.Connection, api: asyncpg.Connection
) -> None:
    person = str(await owner.fetchval("SELECT id FROM nexus.users WHERE email = 'a@example.test'"))
    await be(api, "", person)
    assert await api.fetchval("SELECT string_agg(email, ',') FROM nexus.users") == "a@example.test"
    assert await api.fetchval("SELECT count(*) FROM nexus.sessions") == 1
    assert await api.execute("UPDATE nexus.users SET display_name = 'new'") == "UPDATE 1"
    for command in (
        "SELECT password_hash FROM nexus.users",
        "UPDATE nexus.users SET is_super_admin = true",
        "UPDATE nexus.sessions SET expires_at = 'infinity'",
        "SELECT FROM nexus.bootstrap_tokens",
        "SELECT FROM nexus.outbox_events",
    ):
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await api.execute(command)


async def test_the_audit_log_can_only_grow(owner: asyncpg.Connection, api: asyncpg.Connection) -> None:
    await be(api, A)
    await api.execute(
        f"INSERT INTO nexus.audit_logs (org_id, actor_type, actor_id, action, outcome) VALUES ('{A}', 'USER', 'x', 'x', 'DENIED')"
    )
    partition = await owner.fetchval("SELECT tableoid::regclass::text FROM nexus.audit_logs LIMIT 1")
    for table in ("nexus.audit_logs", partition):
        for command in (f"DELETE FROM {table}", f"UPDATE {table} SET action = 'y'"):
            for connection in (api, owner):  # privileges stop the API, a trigger stops the owner
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    await connection.execute(command)
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await api.execute(f"SELECT FROM {partition}")
    await owner.execute("SET ROLE nexus_system")
    for command in (
        "DELETE FROM nexus.audit_logs",
        "UPDATE nexus.audit_logs SET action = 'y'",
        f"DELETE FROM {partition}",
    ):
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await owner.execute(command)


async def test_new_partitions_are_closed_too(owner: asyncpg.Connection, api: asyncpg.Connection) -> None:
    await owner.execute("SET ROLE nexus_system")
    await owner.execute("SELECT nexus.ensure_month_partition('audit_logs', '2099-01-01')")
    for parent in ("jobs", "missing", "audit_logs; DROP SCHEMA nexus"):
        with pytest.raises(asyncpg.InvalidParameterValueError):
            await owner.execute("SELECT nexus.ensure_month_partition($1, '2099-01-01')", parent)
    await owner.execute("RESET ROLE")
    for command in (
        "SELECT FROM nexus.audit_logs_209901",
        "SELECT nexus.ensure_month_partition('audit_logs', '2099-02-01')",
    ):
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await api.execute(command)
