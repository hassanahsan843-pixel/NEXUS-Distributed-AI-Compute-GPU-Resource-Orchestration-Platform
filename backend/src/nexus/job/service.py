"""Use cases of jobs. The only part of this module that others may import."""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Row

from nexus.job import repository
from nexus.job.domain import (
    FINAL,
    REASONS,
    JobState,
    JobStateChanged,
    JobSubmitted,
    check_transition,
)
from nexus.job.rules import (
    DATASET,
    SpecificationRefused,
    advice,
    check,
    fingerprint,
    hashed,
    need_of,
    specification,
)
from nexus.job.schemas import Job, JobEvent, JobSpec, ValidationReport
from nexus.organization.service import teams_of
from nexus.platform.errors import FieldError, InvalidState, NotFound
from nexus.platform.events import Envelope
from nexus.platform.http import Client, FieldProblem, Page, Principal
from nexus.platform.idempotency import Reply, once
from nexus.platform.ratelimit import Limit, RateLimiter
from nexus.platform.relay import Consumer
from nexus.platform.uow import Transaction, UnitOfWork
from nexus.queue.service import Queue, find_queue, over_ceiling
from nexus.resource.service import Fit, fit_of

SUBMISSIONS = Limit("submissions", 300, burst=100)


@dataclass(frozen=True, slots=True)
class Findings:
    errors: list[FieldError]
    fit: Fit = "NEVER"
    queue: Queue | None = None
    dataset: UUID | None = None


class Jobs:
    def __init__(self, api: UnitOfWork, limiter: RateLimiter) -> None:
        self._api, self._limiter = api, limiter

    async def submit(self, caller: Principal, tree: Any, key: str, client: Client) -> Reply:
        org = caller.organization
        await self._limiter.check(SUBMISSIONS, str(org))
        spec = specification(tree)

        async def change(tx: Transaction) -> Reply:
            async def work() -> Reply:
                team = await _team(tx, caller, spec)
                if isinstance(team, FieldError):
                    raise SpecificationRefused([team, *check(spec, datetime.now(UTC))])
                found = await _examine(tx, org, team, spec)
                if found.errors or found.queue is None:
                    raise SpecificationRefused(found.errors)
                row = await _store(tx, caller, org, team, found.queue, found.dataset, spec)
                return Reply(202, _job(row).model_dump(mode="json", exclude_none=True))

            request = spec.model_dump(mode="json")
            return await once(tx, key=key, endpoint="POST /jobs", request=request, work=work)

        return await self._api.run(caller.actor(client), change)

    async def validate(self, caller: Principal, tree: Any) -> ValidationReport:
        org = caller.organization
        try:
            spec = specification(tree)
        except SpecificationRefused as error:
            return _report(list(error.errors), [], "NEVER")
        async with self._api(caller.actor()) as tx:
            team = await _team(tx, caller, spec)
            if isinstance(team, FieldError):
                return _report([team, *check(spec, datetime.now(UTC))], advice(spec), "NEVER")
            found = await _examine(tx, org, team, spec)
        return _report(found.errors, advice(spec), found.fit)

    async def list(self, caller: Principal, page: Page, **by: object) -> tuple[Sequence[Job], UUID | None]:
        scope = caller.scope("job:read")
        teams = None if scope.everywhere else scope.teams
        async with self._api(caller.actor()) as tx:
            rows = await repository.jobs(tx, caller.organization, page.limit + 1, page.after, teams, by)
        shown = [_job(row) for row in rows[: page.limit]]
        return shown, shown[-1].id if len(rows) > page.limit else None

    async def by_state(self, caller: Principal) -> dict[str, int]:
        """Unfinished jobs, and those that finished within a day."""
        scope = caller.scope("job:read")
        teams = None if scope.everywhere else scope.teams
        async with self._api(caller.actor()) as tx:
            return await repository.by_state(tx, caller.organization, teams)

    async def get(self, caller: Principal, job: UUID) -> Job:
        async with self._api(caller.actor()) as tx:
            row = await _readable(tx, caller, job)
            ahead = await repository.ahead(tx, row.org_id, job) if row.state == "QUEUED" else None
        return _job(row, None if ahead is None else ahead + 1)

    async def events(
        self, caller: Principal, job: UUID, page: Page
    ) -> tuple[Sequence[JobEvent], UUID | None]:
        async with self._api(caller.actor()) as tx:
            row = await _readable(tx, caller, job)
            rows = await repository.events(tx, row.org_id, job, page.limit + 1, page.after)
        shown = [JobEvent.model_validate(e, from_attributes=True) for e in rows[: page.limit]]
        return shown, shown[-1].id if len(rows) > page.limit else None


async def _readable(tx: Transaction, caller: Principal, job: UUID) -> Row[Any]:
    row = await repository.job(tx, caller.organization, job)
    if row is None:
        raise NotFound
    caller.require("job:read", row.team_id)
    return row


def _job(row: Row[Any], position: int | None = None) -> Job:
    text = REASONS.get(row.state_reason or "")
    if errors := row.state_detail.get("errors"):
        text = f"{text}: " + "; ".join(f"{e['field']}: {e['message']}" for e in errors)
    return Job(
        **{name: getattr(row, name) for name in Job.model_fields if hasattr(row, name)},
        reason=row.state_reason,
        reason_text=text,
        queue_position=position,
        simulated=False,  # known only when nodes are chosen (generation 2)
    )


def _report(errors: list[FieldError], warnings: list[FieldError], fit: Fit) -> ValidationReport:
    def shown(found: list[FieldError]) -> list[FieldProblem]:
        return [FieldProblem(field=e.field, code=e.code, message=e.message) for e in found]

    return ValidationReport(
        valid=not errors,
        errors=shown(errors),
        warnings=shown(warnings),
        fit=fit,
        quota_remaining={},  # quotas follow with G2-T06
    )


async def _team(tx: Transaction, caller: Principal, spec: JobSpec) -> UUID | FieldError:
    """The team that owns the job. It may be left out if only one is possible."""
    known = await teams_of(tx, caller.organization)
    if spec.team_id is not None:
        if spec.team_id not in known:
            return FieldError("team_id", "VALIDATION_FAILED", "There is no such team")
        caller.require("job:create", spec.team_id)
        return spec.team_id
    scope = caller.scope("job:create")
    possible = [team for team in known if scope.covers(team)]
    if len(possible) == 1:
        return possible[0]
    message = "Choose one of your teams" if possible else "This organization has no team"
    return FieldError("team_id", "VALIDATION_FAILED", message)


async def _examine(tx: Transaction, org: UUID, team: UUID, spec: JobSpec) -> Findings:
    errors = check(spec, datetime.now(UTC))
    fit: Fit = "NEVER"
    if not errors:
        fit, unfit = await fit_of(tx, org, need_of(spec))
        errors += [FieldError(field, "UNSATISFIABLE", message) for field, message in unfit]
    queue = await find_queue(tx, org, team, spec.queue)
    if queue is None:
        errors.append(FieldError("queue", "VALIDATION_FAILED", "This team has no queue with this name"))
    elif over_ceiling(queue, spec.scheduling.priority):
        message = f"The highest priority of this queue is {queue.max_priority}"
        errors.append(FieldError("scheduling.priority", "PRIORITY_NOT_ALLOWED", message))
    dataset = None
    if spec.data.dataset is not None and (named := DATASET.fullmatch(spec.data.dataset)):
        dataset = await repository.dataset(tx, org, team, named["name"], int(named["version"]))
        if dataset is None:
            errors.append(FieldError("data.dataset", "VALIDATION_FAILED", "This team has no such dataset"))
    return Findings(errors, fit, queue, dataset)


async def _store(
    tx: Transaction,
    caller: Principal,
    org: UUID,
    team: UUID,
    queue: Queue,
    dataset: UUID | None,
    spec: JobSpec,
) -> Row[Any]:
    need, reason = need_of(spec), "WAITING_FOR_VALIDATION"
    complete = spec.model_dump(mode="json", exclude_none=True)
    row = await repository.add(
        tx,
        org=org,
        team=team,
        queue=queue.id,
        user=caller.user_id,
        name=spec.name,
        type=spec.type,
        reason=reason,
        priority=spec.scheduling.priority,
        spec=json.dumps(complete),
        spec_hash=hashed(complete),
        fingerprint=fingerprint(spec),
        nodes=need.nodes,
        cpu=need.cpu_millis,
        memory=need.memory_bytes,
        gpus=need.gpus,
        gpu_models=sorted(need.gpu_models) or None,
        gpu_memory=need.gpu_memory_bytes,
        dataset=dataset,
        timeout=spec.execution.timeout_seconds,
        retries=spec.recovery.retries,
        recoveries=spec.recovery.max_recoveries,
        checkpointing=spec.recovery.checkpointing,
        preemptible=spec.scheduling.preemptible,
        deadline=spec.scheduling.deadline_at,
    )
    await repository.add_event(tx, org, row.id, "submitted", None, "SUBMITTED", reason, {})
    event = JobSubmitted(job_type=spec.type, team_id=team, queue_id=queue.id)
    tx.emit(event, entity_id=row.id, entity_version=row.version)
    tx.audit("job.submit", "job", row.id, detail={"team": str(team)})
    return row


async def change_state(
    tx: Transaction,
    job: Row[Any],
    before: JobState,
    after: JobState,
    reason: str | None = None,
    errors: list[FieldError] | None = None,
) -> None:
    """The only way to another state: it checks the transition and writes history and event. The caller holds
    the lock of the row."""
    check_transition(before, after)
    detail = {"errors": [{"field": e.field, "code": e.code, "message": e.message} for e in errors or ()]}
    detail = detail if errors else {}
    final = after in FINAL
    version = await repository.change_state(tx, job.org_id, job.id, before, after, reason, detail, final)
    if version is None:
        raise InvalidState(f"The job is no longer in the state {before}")
    attempt = job.current_attempt or None
    await repository.add_event(
        tx, job.org_id, job.id, "state_changed", before, after, reason, detail, attempt
    )
    event = JobStateChanged(
        from_state=before, to_state=after, reason=reason, attempt_no=attempt, team_id=job.team_id
    )
    tx.emit(event, entity_id=job.id, entity_version=version)


async def _validate_stored(tx: Transaction, event: Envelope) -> None:
    """SUBMITTED to QUEUED or FAILED. The cluster may have changed since the submission. From generation 3 on,
    the image is resolved here, which takes too long for the answer to a request."""
    if event.org_id is None:
        return
    job = await repository.job(tx, event.org_id, event.entity_id, lock=True)
    if job is None or job.state != "SUBMITTED":
        return
    await change_state(tx, job, "SUBMITTED", "VALIDATING")
    found = await _examine(tx, job.org_id, job.team_id, JobSpec.model_validate(job.spec))
    if found.errors:
        await change_state(tx, job, "VALIDATING", "FAILED", "VALIDATION_FAILED", found.errors)
    else:
        await change_state(tx, job, "VALIDATING", "QUEUED", "WAITING_FOR_SCHEDULER")


VALIDATOR = Consumer("job-validator", frozenset({JobSubmitted.type}), _validate_stored)
