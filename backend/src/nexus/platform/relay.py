"""Delivers the events of the outbox to consumers in this process (ADR-0006). Kafka follows in Gen 3."""

import logging
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import RowMapping, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from nexus.platform.events import CHANNEL, Envelope
from nexus.platform.live import Hint
from nexus.platform.logging import log_context
from nexus.platform.uow import Actor, Transaction, UnitOfWork

log = logging.getLogger(__name__)
LOCK = 0x4E584F42  # one relay at a time in all processes, which keeps the order
BATCH = 200
DELAYS = (1, 2, 4, 8, 15)  # seconds before each repetition: 5 within about 30 seconds


class PermanentError(Exception):
    """A consumer raises this when repeating cannot help."""


@dataclass(frozen=True, slots=True)
class Consumer:
    """`apply` uses only the transaction it gets. The database then has the effect exactly once."""

    name: str  # stored with each event it has handled, so it never changes
    types: frozenset[str]
    apply: Callable[[Transaction, Envelope], Awaitable[None]]


class Relay:
    def __init__(
        self,
        engine: AsyncEngine,
        consumers: Sequence[Consumer],
        announce: Callable[[Hint], Awaitable[None]] | None = None,
    ) -> None:
        if len({c.name for c in consumers}) != len(consumers):
            raise ValueError("two consumers have the same name")
        self._engine, self._uow, self._consumers = engine, UnitOfWork(engine), tuple(consumers)
        self._announce = announce
        self._not_before: dict[UUID, float] = {}
        self._listening: AsyncConnection | None = None

    async def listen(self, wake: Callable[[], None]) -> None:
        """Calls `wake` when a transaction with events commits. Without it, the relay is only slower."""
        if self._listening is not None:
            driver: Any = (await self._listening.get_raw_connection()).driver_connection
            if not driver.is_closed():
                return
            await self._listening.invalidate()
            await self._listening.close()
            self._listening = None
        connection = await self._engine.connect()
        try:
            driver = (await connection.get_raw_connection()).driver_connection
            await driver.add_listener(CHANNEL, lambda *_: wake())
        except BaseException:
            await connection.invalidate()
            await connection.close()
            raise
        self._listening = connection

    async def close(self) -> None:
        if self._listening is not None:
            await self._listening.invalidate()  # a connection that still listens must not go back to the pool
            await self._listening.close()
            self._listening = None

    async def round(self) -> int:
        """Delivers what is waiting and returns how many events are done."""
        async with self._engine.connect() as leader:
            await leader.execution_options(isolation_level="AUTOCOMMIT")
            if not (await leader.execute(text("SELECT pg_try_advisory_lock(:n)"), {"n": LOCK})).scalar():
                return 0
            try:
                return await self._deliver_all(leader)
            finally:
                await leader.execute(text("SELECT pg_advisory_unlock(:n)"), {"n": LOCK})

    async def _deliver_all(self, leader: AsyncConnection) -> int:
        done, last = 0, UUID(int=0)
        waiting: set[tuple[str, str]] = set()  # keys with a failed event: the later ones wait for it
        while rows := (await leader.execute(_PENDING, {"last": last, "n": BATCH})).mappings().all():
            for row in rows:
                last, key = row["id"], (row["topic"], row["partition_key"])
                if key in waiting:
                    continue
                if time.monotonic() >= self._not_before.get(row["id"], 0) and await self._deliver(row):
                    done += 1
                else:
                    waiting.add(key)
        return done

    async def _deliver(self, row: RowMapping) -> bool:
        id_, attempts = row["id"], row["attempts"] + 1
        hint = Hint.of(row["type"], row["partition_key"], row["org_id"], row["payload"])
        if self._announce and hint and attempts == 1:  # the change is there, whatever the consumers do
            await self._announce(hint)
        failed: list[tuple[Consumer, Exception]] = []
        with log_context(trace_id=row["trace_id"], org_id=row["org_id"] and str(row["org_id"])):
            for consumer in self._consumers:
                if row["type"] in consumer.types:
                    try:
                        await self._consume(consumer, row)
                    except Exception as error:
                        log.warning(
                            "event not handled",
                            exc_info=True,
                            extra={"event_id": id_, "consumer": consumer.name, "attempt": attempts},
                        )
                        failed.append((consumer, error))
            retry = [e for _, e in failed if not isinstance(e, PermanentError)]
            async with self._engine.begin() as connection:
                if retry and attempts <= len(DELAYS):
                    await connection.execute(_FAILED, {"id": id_})
                    self._not_before[id_] = time.monotonic() + DELAYS[attempts - 1]
                    return False
                for consumer, reason in failed:
                    values = {"id": id_, "consumer": consumer.name, "attempts": attempts}
                    await connection.execute(
                        _DEAD, values | {"error": f"{type(reason).__name__}: {reason}"[:2000]}
                    )
                    log.error(
                        "event moved to dead letters", extra={"event_id": id_, "consumer": consumer.name}
                    )
                await connection.execute(_PUBLISHED, {"id": id_})
        self._not_before.pop(id_, None)
        return True

    async def _consume(self, consumer: Consumer, row: RowMapping) -> None:
        """The note that the event was handled is saved with the effect, so a repetition does nothing."""
        async with self._uow(Actor("SYSTEM", consumer.name, org_id=row["org_id"])) as tx:
            new = await tx.connection.execute(_HANDLED, {"consumer": consumer.name, "id": row["id"]})
            if new.scalar():
                names = ("id", "type", "org_id", "created_at", "trace_id", "payload")
                await consumer.apply(tx, Envelope.from_row(**{name: row[name] for name in names}))


_PENDING = text(
    "SELECT * FROM nexus.outbox_events WHERE published_at IS NULL AND id > :last ORDER BY id LIMIT :n"
).columns(payload=JSONB)
_HANDLED = text(
    "INSERT INTO nexus.processed_events (consumer, event_id) VALUES (:consumer, :id)"
    " ON CONFLICT DO NOTHING RETURNING true"
)
_FAILED = text("UPDATE nexus.outbox_events SET attempts = attempts + 1 WHERE id = :id")
_PUBLISHED = text(
    "UPDATE nexus.outbox_events SET attempts = attempts + 1, published_at = now() WHERE id = :id"
)
_DEAD = text(
    "INSERT INTO nexus.dead_letter_events (consumer, event_id, topic, payload, error, attempts)"
    " SELECT CAST(:consumer AS text), id, topic, jsonb_build_object('type', type, 'org_id', org_id, "
    " 'occurred_at', created_at, 'trace_id', trace_id) || payload, CAST(:error AS text), "
    " CAST(:attempts AS int) FROM nexus.outbox_events WHERE id = :id"
    " ON CONFLICT (consumer, event_id) DO UPDATE SET error = excluded.error, attempts = excluded.attempts"
)
