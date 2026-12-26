"""SQL of queues."""

from collections.abc import Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import Row, text

from nexus.platform.uow import Transaction

_LIST = text(
    "SELECT q.id, q.name, q.team_id, q.weight, q.max_queued, q.max_priority::text AS max_priority, q.paused,"
    " CAST(extract(epoch FROM q.max_wait) AS bigint) AS max_wait_seconds, q.version, w.depth,"
    " CAST(extract(epoch FROM now() - w.oldest) AS double precision) AS oldest_wait_seconds"
    " FROM nexus.queues q CROSS JOIN LATERAL (SELECT count(*) AS depth, min(j.queued_at) AS oldest"
    " FROM nexus.jobs j WHERE j.queue_id = q.id AND j.state = 'QUEUED') w"
    " WHERE q.org_id = :org AND (CAST(:after AS uuid) IS NULL OR q.id > :after) ORDER BY q.id LIMIT :limit"
)
# `default` is the queue with this name or, without one, the first queue of the team.
_FIND = text(
    "SELECT id, name, max_priority::text AS max_priority FROM nexus.queues"
    " WHERE org_id = :org AND (team_id IS NULL OR team_id = :team)"
    " AND (name = :name OR :name = 'default' AND team_id = :team) ORDER BY name <> :name, id LIMIT 1"
)


async def queues(tx: Transaction, org: UUID, limit: int, after: UUID | None) -> Sequence[Row[Any]]:
    return (await tx.connection.execute(_LIST, {"org": org, "limit": limit, "after": after})).all()


async def find(tx: Transaction, org: UUID, team: UUID, name: str) -> Row[Any] | None:
    row = {"org": org, "team": team, "name": name}
    return (await tx.connection.execute(_FIND, row)).one_or_none()
