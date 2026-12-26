"""HTTP endpoints of queues. Creating and changing them follows with G2-T06."""

from fastapi import APIRouter

from nexus.platform.http import Caller, Paging, cursor_of, needs, problems
from nexus.queue.schemas import QueuePage
from nexus.queue.service import Queues


def create_router(service: Queues) -> APIRouter:
    router = APIRouter(tags=["Queues"])

    @router.get(
        "/queues",
        operation_id="listQueues",
        openapi_extra=needs("queue:read"),
        summary="List queues with depth and waiting time",
        response_model_exclude_none=True,
        responses=problems(400, 401, 403, 429),
    )
    async def queues(caller: Caller, page: Paging) -> QueuePage:
        items, last = await service.list(caller, page)
        return QueuePage(items=items, next_cursor=cursor_of(last) if last else None)

    return router
