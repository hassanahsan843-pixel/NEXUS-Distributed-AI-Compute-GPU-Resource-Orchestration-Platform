"""Unit of work: one transaction that holds a change, its events and its audit entries (LLD, section 2)."""

import asyncio
import json
import random
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Mapping
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from nexus.platform.errors import NameTaken
from nexus.platform.events import CHANNEL, EventData
from nexus.platform.logging import current, redact

RETRYABLE = {"40001", "40P01"}  # serialization failure, deadlock
ATTEMPTS = 4  # the first and three repetitions


def sqlstate(error: DBAPIError) -> str | None:
    return getattr(error.orig, "sqlstate", None)


@contextmanager
def unique_name() -> Iterator[None]:
    """Turns the refusal of a second row with the same name into an answer for the caller."""
    try:
        yield
    except DBAPIError as error:
        if sqlstate(error) == "23505":
            raise NameTaken from None
        raise


@dataclass(frozen=True, slots=True)
class Actor:
    """Who acts, and in which organization. The API then sees only its rows."""

    type: Literal["USER", "API_KEY", "AGENT", "SYSTEM"]
    id: str
    org_id: UUID | None = None
    user_id: UUID | None = None
    source_ip: str | None = None


class Transaction:
    def __init__(self, connection: AsyncConnection, actor: Actor) -> None:
        self.connection, self.actor = connection, actor
        self._events: list[dict[str, Any]] = []
        self._audit: list[dict[str, Any]] = []

    def emit(
        self, event: EventData, *, entity_id: UUID, entity_version: int, key: UUID | None = None
    ) -> None:
        """Announces a change. Events with one key are delivered in order; by default it is the entity."""
        payload = {
            "entity_id": str(entity_id),
            "entity_version": entity_version,
            "data": event.model_dump(mode="json"),
        }
        self._events.append(
            {
                "org": self.actor.org_id,
                "topic": event.topic,
                "key": str(key or entity_id),
                "type": event.type,
                "payload": json.dumps(payload),
                "trace": current("trace_id"),
            }
        )

    def audit(
        self,
        action: str,
        target_type: str | None = None,
        target_id: object = None,
        *,
        outcome: Literal["SUCCESS", "DENIED", "ERROR"] = "SUCCESS",
        detail: Mapping[str, Any] | None = None,
    ) -> None:
        """Records who did what. A refusal needs its own unit of work, because the refused one is undone."""
        self._audit.append(
            {
                "org": self.actor.org_id,
                "actor_type": self.actor.type,
                "actor_id": self.actor.id,
                "action": action,
                "target_type": target_type,
                "target_id": None if target_id is None else str(target_id),
                "outcome": outcome,
                "ip": self.actor.source_ip,
                "trace": current("trace_id"),
                "detail": json.dumps(redact(dict(detail or {}))),
            }
        )

    async def flush(self) -> None:
        """Written last: the changed rows are locked by then, so events of one entity get IDs in order."""
        if self._audit:
            await self.connection.execute(_AUDIT, self._audit)
        for event in self._events:  # one by one, so that the IDs follow the order of the calls
            await self.connection.execute(_EVENT, event)
        if self._events:
            await self.connection.execute(text("SELECT pg_notify(:c, '')"), {"c": CHANNEL})
        self._audit, self._events = [], []


_AUDIT = text(
    "INSERT INTO nexus.audit_logs (org_id, actor_type, actor_id, action, target_type, target_id, outcome,"
    " source_ip, trace_id, detail) VALUES (:org, :actor_type, :actor_id, :action, :target_type, :target_id,"
    " :outcome, CAST(CAST(:ip AS text) AS inet), :trace, CAST(CAST(:detail AS text) AS jsonb))"
)
_EVENT = text(
    "INSERT INTO nexus.outbox_events (org_id, topic, partition_key, type, payload, trace_id)"
    " VALUES (:org, :topic, :key, :type, CAST(CAST(:payload AS text) AS jsonb), :trace)"
)


class UnitOfWork:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    @asynccontextmanager
    async def __call__(self, actor: Actor) -> AsyncIterator[Transaction]:
        """Commits at the end of the block. An error undoes everything, including events and audit entries."""
        async with self._engine.begin() as connection:
            # Valid until the end of the transaction, so the next user of the connection does not inherit it.
            await connection.execute(
                text(
                    "SELECT set_config('nexus.org_id', :org, true), set_config('nexus.user_id', :user, true)"
                ),
                {"org": str(actor.org_id or ""), "user": str(actor.user_id or "")},
            )
            transaction = Transaction(connection, actor)
            yield transaction
            await transaction.flush()

    async def run[T](self, actor: Actor, work: Callable[[Transaction], Awaitable[T]]) -> T:
        """Like the block, but repeated after a deadlock. So `work` may change only the database."""
        for attempt in range(1, ATTEMPTS + 1):
            try:
                async with self(actor) as transaction:
                    return await work(transaction)
            except DBAPIError as error:
                if sqlstate(error) not in RETRYABLE or attempt == ATTEMPTS:
                    raise
            await asyncio.sleep(random.uniform(0.01, 0.05) * 2**attempt)  # noqa: S311
        raise AssertionError("not reachable")
