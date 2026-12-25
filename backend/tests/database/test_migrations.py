"""The migrations create the designed schema, can go back, and fail without leaving traces."""

import asyncio
from pathlib import Path

import asyncpg
import pytest
from conftest import URL as OFFLINE

from nexus.platform.config import Settings
from nexus.platform.migrate import migrate

from .conftest import API, SYSTEM, NewDatabase, settings, url

REFERENCE = Path(__file__).parents[3] / "docs/database/schema.sql"
# Everything that decides how a table behaves. The first column is the table (or type or function) it belongs to.
CATALOG = {
    "columns": """SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull, pg_get_expr(d.adbin, d.adrelid)
        FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid LEFT JOIN pg_attrdef d ON (d.adrelid, d.adnum) = (c.oid, a.attnum)
        WHERE c.relnamespace = 'nexus'::regnamespace AND c.relkind IN ('r', 'p') AND a.attnum > 0""",
    "constraints": "SELECT c.relname, conname, pg_get_constraintdef(k.oid) FROM pg_constraint k JOIN pg_class c ON c.oid = conrelid"
    " WHERE connamespace = 'nexus'::regnamespace",
    "indexes": "SELECT tablename, indexname, indexdef FROM pg_indexes WHERE schemaname = 'nexus'",
    "triggers": """SELECT c.relname, pg_get_triggerdef(t.oid) FROM pg_trigger t JOIN pg_class c ON c.oid = tgrelid
        WHERE NOT tgisinternal""",
    "policies": "SELECT tablename, policyname, permissive, roles, cmd, qual, with_check FROM pg_policies WHERE schemaname = 'nexus'",
    "row security": """SELECT relname, relrowsecurity, relkind, relacl::text FROM pg_class
        WHERE relnamespace = 'nexus'::regnamespace AND relkind IN ('r', 'p')""",
    "column privileges": """SELECT c.relname, attname, attacl::text FROM pg_attribute a JOIN pg_class c ON c.oid = attrelid
        WHERE c.relnamespace = 'nexus'::regnamespace AND attacl IS NOT NULL""",
    "types": "SELECT t.typname, enumlabel, enumsortorder FROM pg_enum JOIN pg_type t ON t.oid = enumtypid",
    "functions": "SELECT proname, pg_get_functiondef(oid), proacl::text FROM pg_proc WHERE pronamespace = 'nexus'::regnamespace",
    "roles": "SELECT 'roles', id, description FROM nexus.roles",
    "job transitions": "SELECT 'job_transitions', from_state::text, to_state::text FROM nexus.job_transitions",
    "schema": "SELECT nspname, nspacl::text FROM pg_namespace WHERE nspname = 'nexus'",
}


async def test_the_migrations_create_the_designed_schema(new_database: NewDatabase) -> None:
    await migrate(settings(await new_database("migrated")))
    async with asyncio.TaskGroup() as group:
        migrated = group.create_task(asyncpg.connect(url("migrated")))
        reference = group.create_task(asyncpg.connect(url(await new_database("reference"))))
    real, designed = migrated.result(), reference.result()
    try:
        await designed.execute(REFERENCE.read_text(encoding="utf-8"))
        for name, query in CATALOG.items():
            found = {tuple(map(str, row)) for row in await real.fetch(query)}
            wanted = {tuple(map(str, row)) for row in await designed.fetch(query)}
            delivered = {row[0] for row in found}
            assert found, name
            assert found == {row for row in wanted if row[0] in delivered}, name
        tables = await real.fetchval(
            "SELECT count(*) FROM pg_class WHERE relnamespace = 'nexus'::regnamespace"
            " AND relkind IN ('r', 'p') AND NOT relispartition"
        )
        assert tables == 23  # ERD.md, section 2, generation 1
    finally:
        await real.close()
        await designed.close()


async def test_up_again_down_and_up(new_database: NewDatabase) -> None:
    name = await new_database("steps")
    assert await migrate(settings(name)) == "0003"
    connection = await asyncpg.connect(url(name))
    await connection.execute("INSERT INTO nexus.organizations (name, slug) VALUES ('Kept', 'kept')")
    assert await migrate(settings(name)) == "0003"
    assert await connection.fetchval("SELECT count(*) FROM nexus.organizations") == 1
    assert await migrate(settings(name), "0001") == "0001"
    assert await migrate(settings(name)) == "0003"
    assert await migrate(settings(name), "base") is None
    assert await connection.fetchval("SELECT to_regnamespace('nexus')") is None
    assert await migrate(settings(name)) == "0003"
    await connection.close()


async def test_a_failed_migration_leaves_no_trace(new_database: NewDatabase) -> None:
    name = await new_database("broken")
    connection = await asyncpg.connect(url(name))
    # Stops the migration near its end, when all tables exist.
    await connection.execute("CREATE FUNCTION public.stop() RETURNS event_trigger LANGUAGE plpgsql AS "
                             "$$ BEGIN IF tg_tag = 'REVOKE' THEN RAISE 'stopped'; END IF; END $$")  # fmt: skip
    await connection.execute("CREATE EVENT TRIGGER stop ON ddl_command_end EXECUTE FUNCTION public.stop()")
    with pytest.raises(asyncpg.RaiseError, match="stopped"):
        await migrate(settings(name))
    assert await connection.fetchval("SELECT to_regnamespace('nexus')") is None
    assert await connection.fetchval("SELECT to_regclass('public.alembic_version')") is None
    await connection.execute("DROP EVENT TRIGGER stop")
    assert await migrate(settings(name)) == "0003"
    await connection.close()


async def test_two_migrations_at_once(new_database: NewDatabase) -> None:
    name = await new_database("twice")
    assert await asyncio.gather(*(migrate(settings(name)) for _ in range(3))) == ["0003"] * 3


async def test_the_roles_have_their_passwords_and_no_special_rights(database: str) -> None:
    for role, password in (("nexus_api", API), ("nexus_system", SYSTEM)):
        with pytest.raises(asyncpg.InvalidPasswordError):
            await asyncpg.connect(url(database, role, "wrong"))
        connection = await asyncpg.connect(url(database, role, password))
        rights = await connection.fetchrow(
            "SELECT rolsuper, rolcreaterole, rolcreatedb, rolreplication, rolbypassrls FROM pg_roles"
            " WHERE rolname = current_user"
        )
        assert rights is not None
        assert list(rights) == [False, False, False, False, role == "nexus_system"]
        for command in (
            "CREATE TABLE nexus.x ()",
            "CREATE TABLE public.x ()",
            "SELECT FROM public.alembic_version",
        ):
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await connection.execute(command)
        await connection.close()


@pytest.mark.parametrize("environment", ["staging", "production"])
async def test_going_back_is_refused_where_data_matters(environment: str) -> None:
    there = Settings(service="migrate", environment=environment, database_owner_url=OFFLINE)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="deletes data"):
        await migrate(there, "base")
