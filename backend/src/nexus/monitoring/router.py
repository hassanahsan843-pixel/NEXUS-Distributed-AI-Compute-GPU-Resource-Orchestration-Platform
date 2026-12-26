"""HTTP endpoint of the cluster as a whole. Time series follow with G5."""

from fastapi import APIRouter

from nexus.monitoring.schemas import ClusterMetrics
from nexus.monitoring.service import Monitoring
from nexus.platform.http import Caller, needs, problems


def create_router(service: Monitoring) -> APIRouter:
    router = APIRouter(tags=["Monitoring"])

    @router.get(
        "/metrics/cluster",
        operation_id="getClusterMetrics",
        openapi_extra=needs("metrics:read"),
        summary="Capacity, allocation and use",
        response_model_exclude_none=True,
        responses=problems(400, 401, 403, 429),
    )
    async def cluster(caller: Caller) -> ClusterMetrics:
        return await service.cluster(caller)

    return router
