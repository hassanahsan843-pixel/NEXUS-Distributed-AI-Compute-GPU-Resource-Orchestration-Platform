"""Hints that something has changed. They go through Redis from the relay to every api process (ADR-0020).

A hint is not the truth and can get lost. Whoever receives one reads the new state from the API.
"""

import json
import logging
import time
from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

from redis.asyncio import Redis
from redis.exceptions import RedisError

log = logging.getLogger(__name__)
CHANNEL = "nexus:live"
PAUSE = 5.0  # seconds without Redis after an error, so that not every event waits for it
Entity = Literal["job", "node", "gpu"]
_ENTITIES: dict[str, Entity] = {"job": "job", "node": "node", "gpu": "gpu"}


@dataclass(frozen=True, slots=True)
class Hint:
    entity: Entity
    id: UUID
    version: int
    key: UUID  # the job or node it belongs to: a GPU belongs to a node
    org: UUID | None
    team: UUID | None

    @classmethod
    def of(cls, type: str, key: str, org: UUID | None, payload: dict[str, Any]) -> "Hint | None":
        """From a row of the outbox. None: nobody watches this kind of event."""
        entity = _ENTITIES.get(type.partition(".")[0])
        if entity is None:
            return None
        team = payload["data"].get("team_id")
        return cls(
            entity,
            UUID(payload["entity_id"]),
            payload["entity_version"],
            UUID(key),
            org,
            UUID(team) if team else None,
        )

    def dump(self) -> str:
        ids = {"id": self.id, "key": self.key, "org": self.org, "team": self.team}
        return json.dumps(
            {"entity": self.entity, "version": self.version}
            | {name: value and str(value) for name, value in ids.items()}
        )

    @classmethod
    def load(cls, text: str | bytes) -> "Hint":
        found = json.loads(text)
        org, team = found["org"], found["team"]
        return cls(
            _ENTITIES[found["entity"]],
            UUID(found["id"]),
            int(found["version"]),
            UUID(found["key"]),
            UUID(org) if org else None,
            UUID(team) if team else None,
        )


class Announcer:
    def __init__(self, redis: Redis) -> None:
        self._redis, self._pause_until = redis, 0.0

    async def __call__(self, hint: Hint) -> None:
        """Never fails and never waits long: events must go on without Redis."""
        if time.monotonic() < self._pause_until:
            return
        try:
            await self._redis.publish(CHANNEL, hint.dump())
        except (RedisError, OSError, TimeoutError) as error:
            self._pause_until = time.monotonic() + PAUSE
            log.warning("Redis is away, live updates are late", extra={"error": type(error).__name__})

    async def close(self) -> None:
        await self._redis.aclose()
