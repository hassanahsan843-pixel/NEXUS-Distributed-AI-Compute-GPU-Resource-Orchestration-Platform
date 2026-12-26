"""Body of the endpoint of the cluster. The contract is docs/api/openapi.yaml."""

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, Field

from nexus.resource.service import Capacity

Whole = Annotated[int, Field(json_schema_extra={"format": "int64"})]


class ClusterMetrics(BaseModel):
    """Capacity, allocation and use are three different things. What nobody measures is missing, not zero."""

    nodes_by_state: dict[str, int]
    cpu_millis: Capacity
    memory_bytes: Capacity
    gpus: Capacity
    gpus_measured: int
    gpu_utilization_pct: float | None = None
    gpu_memory_used_bytes: Whole | None = None
    jobs_by_state: dict[str, int]
    fragmentation: float | None = None  # from generation 6
    simulated_share: float
    as_of: datetime
