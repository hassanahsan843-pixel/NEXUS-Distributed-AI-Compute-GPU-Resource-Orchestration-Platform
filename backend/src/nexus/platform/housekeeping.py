"""Daily work on platform tables: future partitions, end of retention (database design, section 5)."""

import logging

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

log = logging.getLogger(__name__)
PARTITIONED = ("audit_logs",)
EXPIRED = {
    "outbox_events": text(
        "DELETE FROM nexus.outbox_events WHERE ctid = ANY (ARRAY("
        "SELECT ctid FROM nexus.outbox_events WHERE published_at < now() - interval '7 days'"
        " LIMIT :batch FOR UPDATE SKIP LOCKED))"
    ),
    "processed_events": text(
        "DELETE FROM nexus.processed_events WHERE ctid = ANY (ARRAY("
        "SELECT ctid FROM nexus.processed_events WHERE processed_at < now() - interval '30 days'"
        " LIMIT :batch FOR UPDATE SKIP LOCKED))"
    ),
    "idempotency_keys": text(
        "DELETE FROM nexus.idempotency_keys WHERE ctid = ANY (ARRAY("
        "SELECT ctid FROM nexus.idempotency_keys WHERE created_at < now() - interval '24 hours'"
        " LIMIT :batch FOR UPDATE SKIP LOCKED))"
    ),
    "sessions": text(
        "DELETE FROM nexus.sessions WHERE ctid = ANY (ARRAY("
        "SELECT ctid FROM nexus.sessions WHERE least(expires_at, revoked_at) < now() - interval '30 days'"
        " LIMIT :batch FOR UPDATE SKIP LOCKED))"
    ),
    "api_keys": text(
        "DELETE FROM nexus.api_keys WHERE ctid = ANY (ARRAY("
        "SELECT ctid FROM nexus.api_keys WHERE least(expires_at, revoked_at) < now() - interval '30 days'"
        " LIMIT :batch FOR UPDATE SKIP LOCKED))"
    ),
    "bootstrap_tokens": text(
        "DELETE FROM nexus.bootstrap_tokens WHERE ctid = ANY (ARRAY("
        "SELECT ctid FROM nexus.bootstrap_tokens WHERE expires_at < now() - interval '30 days'"
        " LIMIT :batch FOR UPDATE SKIP LOCKED))"
    ),
    "invitations": text(
        "DELETE FROM nexus.invitations WHERE ctid = ANY (ARRAY("
        "SELECT ctid FROM nexus.invitations WHERE expires_at < now() - interval '30 days'"
        " LIMIT :batch FOR UPDATE SKIP LOCKED))"
    ),
}
BATCH = 5000
LOCK = 0x4E584850


async def housekeeping(engine: AsyncEngine) -> None:
    """Can run in several processes at once: each takes the rows that no other holds."""
    async with engine.begin() as connection:
        # "IF NOT EXISTS" still fails when two processes create the same partition at the same moment.
        await connection.execute(text("SELECT pg_advisory_xact_lock(:n)"), {"n": LOCK})
        await connection.execute(
            text(
                "SELECT nexus.ensure_month_partition(t, (current_date + make_interval(months => m))::date)"
                " FROM unnest(CAST(:tables AS text[])) t, generate_series(0, 2) m"
            ),
            {"tables": list(PARTITIONED)},
        )
    for table, delete in EXPIRED.items():
        total = 0
        while True:  # small transactions, so that nobody waits long
            async with engine.begin() as connection:
                count = (await connection.execute(delete, {"batch": BATCH})).rowcount
            total += count
            if count < BATCH:
                break
        if total:
            log.info("expired rows deleted", extra={"table": table, "rows": total})
