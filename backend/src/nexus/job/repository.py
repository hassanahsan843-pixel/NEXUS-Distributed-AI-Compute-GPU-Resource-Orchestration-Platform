"""SQL of jobs. It runs with the role of the API and with the one that sees all organizations, so every query
names the organization."""

import json
from collections.abc import Collection, Mapping, Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import Row, text
from sqlalchemy.dialects.postgresql import JSONB

from nexus.platform.uow import Transaction

_ADD = text(
    "INSERT INTO nexus.jobs (org_id, team_id, queue_id, submitted_by, name, type, state_reason, priority,"
    " spec, spec_hash, fingerprint, num_nodes, cpu_millis, mem_bytes, gpus_per_node, gpu_models,"
    " gpu_mem_bytes, dataset_version_id, timeout, max_retries, max_recoveries, checkpointing, preemptible,"
    " deadline_at)"
    " VALUES (:org, :team, :queue, :user, :name, CAST(CAST(:type AS text) AS nexus.job_type), :reason,"
    " CAST(CAST(:priority AS text) AS nexus.priority_class), CAST(CAST(:spec AS text) AS jsonb), :spec_hash,"
    " :fingerprint, :nodes, :cpu, :memory, :gpus, CAST(:gpu_models AS text[]), :gpu_memory, :dataset,"
    " make_interval(secs => :timeout), :retries, :recoveries, :checkpointing, :preemptible, :deadline)"
    " RETURNING id"
)
_LOCK = text("SELECT FROM nexus.jobs WHERE org_id = :org AND id = :id FOR UPDATE")
_GET = text(
    "SELECT id, org_id, name, type::text AS type, state::text AS state, state_reason, state_detail, queue_id,"
    " team_id, submitted_by, spec, version, current_attempt, retries_used, recoveries_used, retried_from,"
    " cancel_requested_at IS NOT NULL AS cancel_requested, submitted_at, started_at, finished_at"
    " FROM nexus.jobs WHERE org_id = :org AND id = :id"
).columns(spec=JSONB, state_detail=JSONB)
_LIST = text(
    "SELECT id, org_id, name, type::text AS type, state::text AS state, state_reason, state_detail, queue_id,"
    " team_id, submitted_by, spec, version, current_attempt, retries_used, recoveries_used, retried_from,"
    " cancel_requested_at IS NOT NULL AS cancel_requested, submitted_at, started_at, finished_at"
    " FROM nexus.jobs WHERE org_id = :org AND (CAST(:before AS uuid) IS NULL OR id < :before)"
    " AND (:everywhere OR team_id = ANY(CAST(:teams AS uuid[])))"
    " AND (CAST(:state AS text) IS NULL OR state::text = :state)"
    " AND (CAST(:type AS text) IS NULL OR type::text = :type)"
    " AND (CAST(:team AS uuid) IS NULL OR team_id = :team)"
    " AND (CAST(:queue AS uuid) IS NULL OR queue_id = :queue)"
    " AND (CAST(:user AS uuid) IS NULL OR submitted_by = :user)"
    " AND (CAST(:start AS timestamptz) IS NULL OR submitted_at >= :start)"
    " AND (CAST(:end AS timestamptz) IS NULL OR submitted_at < :end) ORDER BY id DESC LIMIT :limit"
).columns(spec=JSONB, state_detail=JSONB)
# Finished jobs only of the last day: there are more and more of them.
_BY_STATE = text(
    "SELECT state::text AS state, count(*) AS jobs FROM nexus.jobs WHERE org_id = :org"
    " AND (:everywhere OR team_id = ANY(CAST(:teams AS uuid[])))"
    " AND (finished_at IS NULL OR finished_at > now() - interval '1 day') GROUP BY state ORDER BY state"
)
# The order in which the scheduler begins (jobs_queue_ix).
_AHEAD = text(
    "SELECT count(*) FROM nexus.jobs o JOIN nexus.jobs j ON j.id = :id AND o.queue_id = j.queue_id"
    " WHERE o.org_id = :org AND o.state = 'QUEUED' AND (o.priority > j.priority"
    " OR o.priority = j.priority AND (o.submitted_at, o.id) < (j.submitted_at, j.id))"
)
_CHANGE = text(
    "UPDATE nexus.jobs SET state = CAST(CAST(:after AS text) AS nexus.job_state), state_reason = :reason,"
    " state_detail = CAST(CAST(:detail AS text) AS jsonb), version = version + 1,"
    " queued_at = CASE WHEN :after = 'QUEUED' THEN now() ELSE queued_at END,"
    " finished_at = CASE WHEN :final THEN now() ELSE finished_at END"
    " WHERE org_id = :org AND id = :id AND state = CAST(CAST(:before AS text) AS nexus.job_state)"
    " RETURNING version"
)
_ADD_EVENT = text(
    "INSERT INTO nexus.job_events (org_id, job_id, attempt_no, kind, from_state, to_state, reason, detail,"
    " actor) VALUES (:org, :job, :attempt, :kind, CAST(CAST(:before AS text) AS nexus.job_state),"
    " CAST(CAST(:after AS text) AS nexus.job_state), :reason, CAST(CAST(:detail AS text) AS jsonb), :actor)"
)
_EVENTS = text(
    "SELECT id, kind, from_state::text AS from_state, to_state::text AS to_state, reason, attempt_no, actor,"
    " created_at FROM nexus.job_events WHERE org_id = :org AND job_id = :job"
    " AND (CAST(:after AS uuid) IS NULL OR id > :after) ORDER BY id LIMIT :limit"
)
_DATASET = text(
    "SELECT v.id FROM nexus.dataset_versions v JOIN nexus.datasets d ON d.id = v.dataset_id"
    " WHERE v.org_id = :org AND d.org_id = :org AND d.team_id = :team AND d.name = :name"
    " AND v.version = :version"
)


async def add(tx: Transaction, **values: object) -> Row[Any]:
    added = (await tx.connection.execute(_ADD, values)).scalar_one()
    return (await tx.connection.execute(_GET, {"org": values["org"], "id": added})).one()


async def job(tx: Transaction, org: UUID, id_: UUID, *, lock: bool = False) -> Row[Any] | None:
    row = {"org": org, "id": id_}
    if lock:
        await tx.connection.execute(_LOCK, row)
    return (await tx.connection.execute(_GET, row)).one_or_none()


async def jobs(
    tx: Transaction,
    org: UUID,
    limit: int,
    before: UUID | None,
    teams: Collection[UUID] | None,
    by: Mapping[str, object],
) -> Sequence[Row[Any]]:
    """The newest first. `teams`: None for all."""
    row: dict[str, object] = dict.fromkeys(("state", "type", "team", "queue", "user", "start", "end"))
    seen = {"everywhere": teams is None, "teams": list(teams or ())}
    values = row | dict(by) | seen | {"org": org, "limit": limit, "before": before}
    return (await tx.connection.execute(_LIST, values)).all()


async def by_state(tx: Transaction, org: UUID, teams: Collection[UUID] | None) -> dict[str, int]:
    row = {"org": org, "everywhere": teams is None, "teams": list(teams or ())}
    return {found.state: found.jobs for found in await tx.connection.execute(_BY_STATE, row)}


async def ahead(tx: Transaction, org: UUID, id_: UUID) -> int:
    count: int = (await tx.connection.execute(_AHEAD, {"org": org, "id": id_})).scalar_one()
    return count


async def change_state(
    tx: Transaction,
    org: UUID,
    id_: UUID,
    before: str,
    after: str,
    reason: str | None,
    detail: object,
    final: bool,
) -> int | None:
    row = {"org": org, "id": id_, "before": before, "after": after, "reason": reason, "final": final}
    row |= {"detail": json.dumps(detail)}
    version: int | None = (await tx.connection.execute(_CHANGE, row)).scalar()
    return version


async def add_event(
    tx: Transaction,
    org: UUID,
    job: UUID,
    kind: str,
    before: str | None,
    after: str,
    reason: str | None,
    detail: object,
    attempt: int | None = None,
) -> None:
    row = {"org": org, "job": job, "kind": kind, "before": before, "after": after, "reason": reason}
    more = {"detail": json.dumps(detail), "attempt": attempt, "actor": f"{tx.actor.type}:{tx.actor.id}"}
    await tx.connection.execute(_ADD_EVENT, row | more)


async def events(tx: Transaction, org: UUID, job: UUID, limit: int, after: UUID | None) -> Sequence[Row[Any]]:
    row = {"org": org, "job": job, "limit": limit, "after": after}
    return (await tx.connection.execute(_EVENTS, row)).all()


async def dataset(tx: Transaction, org: UUID, team: UUID, name: str, version: int) -> UUID | None:
    row = {"org": org, "team": team, "name": name, "version": version}
    found: UUID | None = (await tx.connection.execute(_DATASET, row)).scalar()
    return found
