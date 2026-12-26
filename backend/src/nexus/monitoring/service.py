"""Use cases of monitoring. The only part of this module that others may import."""

from nexus.job.service import Jobs
from nexus.monitoring.schemas import ClusterMetrics
from nexus.platform.http import Principal
from nexus.resource.service import Hardware


class Monitoring:
    def __init__(self, hardware: Hardware, jobs: Jobs) -> None:
        self._hardware, self._jobs = hardware, jobs

    async def cluster(self, caller: Principal) -> ClusterMetrics:
        """The nodes the caller can see, and the jobs the caller may read."""
        jobs = await self._jobs.by_state(caller)
        found = await self._hardware.totals(caller)
        return ClusterMetrics(jobs_by_state=jobs, **found)
