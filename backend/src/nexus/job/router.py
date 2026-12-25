"""HTTP endpoints of jobs. A specification comes as JSON or as YAML."""

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request
from pydantic import AwareDatetime

from nexus.job.domain import JobState, JobType
from nexus.job.parsing import parse
from nexus.job.schemas import Job, JobEventPage, JobPage, ValidationReport
from nexus.job.service import Jobs
from nexus.platform.http import Caller, FromClient, Paging, cursor_of, needs, problems

_SCHEMA = {"schema": {"$ref": "#/components/schemas/JobSpec"}}
_BODY = {"required": True, "content": {"application/json": _SCHEMA, "application/yaml": _SCHEMA}}


async def _tree(request: Request) -> Any:
    return parse(await request.body(), request.headers.get("content-type", ""))


Tree = Annotated[Any, Depends(_tree)]
SubmissionKey = Annotated[
    str, Header(alias="Idempotency-Key", min_length=8, max_length=128, pattern="^[!-~]+$")
]


def create_router(service: Jobs) -> APIRouter:
    router = APIRouter(tags=["Jobs"])
    creating = problems(400, 401, 403, 409, 422, 429)

    @router.post(
        "/jobs",
        operation_id="submitJob",
        openapi_extra=needs("job:create") | {"requestBody": _BODY},
        summary="Submit a job",
        status_code=202,
        response_model_exclude_none=True,
        responses=creating,
    )
    async def submit(tree: Tree, key: SubmissionKey, caller: Caller, client: FromClient) -> Job:
        return Job.model_validate((await service.submit(caller, tree, key, client)).body)

    @router.post(
        "/jobs/validate",
        operation_id="validateJob",
        openapi_extra=needs("job:create") | {"requestBody": _BODY},
        summary="Check a specification without submitting it",
        responses=creating,
    )
    async def validate(tree: Tree, caller: Caller) -> ValidationReport:
        return await service.validate(caller, tree)

    @router.get(
        "/jobs",
        operation_id="listJobs",
        openapi_extra=needs("job:read"),
        summary="List jobs",
        response_model_exclude_none=True,
        responses=problems(400, 401, 403, 429),
    )
    async def jobs(
        caller: Caller,
        page: Paging,
        state: JobState | None = None,
        type: JobType | None = None,
        team_id: UUID | None = None,
        queue_id: UUID | None = None,
        submitted_by: UUID | None = None,
        start: Annotated[AwareDatetime | None, Query(alias="from")] = None,
        end: Annotated[AwareDatetime | None, Query(alias="to")] = None,
    ) -> JobPage:
        """The newest first."""
        by = {"state": state, "type": type, "team": team_id, "queue": queue_id, "user": submitted_by}
        items, last = await service.list(caller, page, **by, start=start, end=end)
        return JobPage(items=[*items], next_cursor=cursor_of(last) if last else None)

    @router.get(
        "/jobs/{job_id}",
        operation_id="getJob",
        openapi_extra=needs("job:read"),
        summary="Job details with current reason",
        response_model_exclude_none=True,
        responses=problems(401, 403, 404, 429),
    )
    async def job(job_id: UUID, caller: Caller) -> Job:
        return await service.get(caller, job_id)

    @router.get(
        "/jobs/{job_id}/events",
        operation_id="listJobEvents",
        openapi_extra=needs("job:read"),
        summary="State history",
        response_model_exclude_none=True,
        responses=problems(400, 401, 403, 404, 429),
    )
    async def events(job_id: UUID, caller: Caller, page: Paging) -> JobEventPage:
        items, last = await service.events(caller, job_id, page)
        return JobEventPage(items=[*items], next_cursor=cursor_of(last) if last else None)

    return router
