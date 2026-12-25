"""HTTP endpoints of node pools and bootstrap tokens. Agents use gRPC: nexus/gateway/agents.py."""

from uuid import UUID

from fastapi import APIRouter, Response

from nexus.platform.http import Caller, FromClient, Paging, cursor_of, needs, problems
from nexus.resource.schemas import BootstrapToken, NodePool, NodePoolCreate, NodePoolPage
from nexus.resource.service import Pools


def create_router(service: Pools) -> APIRouter:
    router = APIRouter(tags=["Nodes"])

    @router.get(
        "/node-pools",
        operation_id="listNodePools",
        openapi_extra=needs("node:read"),
        summary="List node pools",
        response_model_exclude_none=True,
        responses=problems(400, 401, 403, 429),
    )
    async def pools(caller: Caller, page: Paging) -> NodePoolPage:
        rows, last = await service.list(caller, page)
        items = [NodePool.model_validate(row, from_attributes=True) for row in rows]
        return NodePoolPage(items=items, next_cursor=cursor_of(last) if last else None)

    @router.post(
        "/node-pools",
        operation_id="createNodePool",
        openapi_extra=needs("node:manage"),
        summary="Create a node pool",
        status_code=201,
        response_model_exclude_none=True,
        responses=problems(400, 401, 403, 409, 422, 429),
    )
    async def create(data: NodePoolCreate, caller: Caller, client: FromClient) -> NodePool:
        return NodePool.model_validate(await service.create(caller, data, client), from_attributes=True)

    @router.post(
        "/node-pools/{pool_id}/bootstrap-tokens",
        operation_id="createBootstrapToken",
        openapi_extra=needs("node:manage"),
        summary="Create a single-use token for one agent",
        status_code=201,
        responses=problems(401, 403, 404, 409, 429),
    )
    async def token(pool_id: UUID, caller: Caller, client: FromClient, response: Response) -> BootstrapToken:
        response.headers["Cache-Control"] = "no-store"
        value, made = await service.create_token(caller, pool_id, client)
        return BootstrapToken(token=value, expires_at=made.expires_at)

    return router
