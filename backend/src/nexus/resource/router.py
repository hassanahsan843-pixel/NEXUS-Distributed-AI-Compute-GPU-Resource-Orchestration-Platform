"""HTTP endpoints of node pools, nodes and GPUs. Agents use gRPC: nexus/gateway/agents.py."""

from uuid import UUID

from fastapi import APIRouter, Response

from nexus.platform.http import Caller, FromClient, Paging, cursor_of, needs, problems
from nexus.resource.domain import GpuHealth, NodeState
from nexus.resource.schemas import (
    BootstrapToken,
    Gpu,
    GpuPage,
    Node,
    NodePage,
    NodePool,
    NodePoolCreate,
    NodePoolPage,
)
from nexus.resource.service import Hardware, Pools


def create_router(service: Pools, hardware: Hardware) -> APIRouter:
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

    @router.get(
        "/nodes",
        operation_id="listNodes",
        openapi_extra=needs("node:read"),
        summary="List nodes",
        response_model_exclude_none=True,
        responses=problems(400, 401, 403, 429),
    )
    async def nodes(
        caller: Caller,
        page: Paging,
        state: NodeState | None = None,
        pool_id: UUID | None = None,
        gpu_model: str | None = None,
        simulated: bool | None = None,
    ) -> NodePage:
        """Without a state, all but the removed ones."""
        items, last = await hardware.nodes(
            caller, page, state=state, pool=pool_id, model=gpu_model, simulated=simulated
        )
        return NodePage(items=items, next_cursor=cursor_of(last) if last else None)

    @router.get(
        "/nodes/{node_id}",
        operation_id="getNode",
        openapi_extra=needs("node:read"),
        summary="Node with inventory and latest samples",
        response_model_exclude_none=True,
        responses=problems(401, 403, 404, 429),
    )
    async def node(node_id: UUID, caller: Caller) -> Node:
        return await hardware.node(caller, node_id)

    @router.get(
        "/gpus",
        operation_id="listGpus",
        openapi_extra=needs("node:read"),
        summary="GPU inventory",
        response_model_exclude_none=True,
        responses=problems(400, 401, 403, 429),
    )
    async def gpus(
        caller: Caller,
        page: Paging,
        node_id: UUID | None = None,
        model: str | None = None,
        health: GpuHealth | None = None,
        allocated: bool | None = None,
    ) -> GpuPage:
        nodes = [node_id] if node_id else None
        items, last = await hardware.gpus(
            caller, page, nodes=nodes, model=model, health=health, allocated=allocated
        )
        return GpuPage(items=items, next_cursor=cursor_of(last) if last else None)

    @router.get(
        "/gpus/{gpu_id}",
        operation_id="getGpu",
        openapi_extra=needs("node:read"),
        summary="One GPU",
        response_model_exclude_none=True,
        responses=problems(401, 403, 404, 429),
    )
    async def gpu(gpu_id: UUID, caller: Caller) -> Gpu:
        return await hardware.gpu(caller, gpu_id)

    return router
