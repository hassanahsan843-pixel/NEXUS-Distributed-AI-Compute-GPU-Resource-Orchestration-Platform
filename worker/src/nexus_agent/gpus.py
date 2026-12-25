"""NVIDIA GPUs through NVML, the library of the driver.

A value the platform does not offer stays unset. It is never reported as zero (FR-RES-04). A query that should
work but fails makes the GPU UNHEALTHY. All calls can block, so the agent runs them in a thread.
"""

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from itertools import combinations
from typing import Any, Protocol

import pynvml as nvml

from nexus_agent import worker_pb2 as pb

log = logging.getLogger(__name__)
HEALTHY, UNHEALTHY, MISSING = pb.GPU_HEALTH_HEALTHY, pb.GPU_HEALTH_UNHEALTHY, pb.GPU_HEALTH_MISSING
COOLER = 5  # degrees below the limit, before a hot GPU counts as healthy again
_UNAVAILABLE = {
    nvml.NVML_ERROR_NOT_SUPPORTED,
    nvml.NVML_ERROR_NO_PERMISSION,
    nvml.NVML_ERROR_FUNCTION_NOT_FOUND,
    nvml.NVML_ERROR_ARGUMENT_VERSION_MISMATCH,
}
_GONE = {nvml.NVML_ERROR_NOT_FOUND, nvml.NVML_ERROR_GPU_IS_LOST}
_ARCHITECTURES = {
    getattr(nvml, name): name.removeprefix("NVML_DEVICE_ARCH_").title()
    for name in dir(nvml)
    if name.startswith("NVML_DEVICE_ARCH_")
}
_LINKS = {
    nvml.NVML_TOPOLOGY_INTERNAL: pb.GpuLink.KIND_SAME_SWITCH,
    nvml.NVML_TOPOLOGY_SINGLE: pb.GpuLink.KIND_SAME_SWITCH,
    nvml.NVML_TOPOLOGY_MULTIPLE: pb.GpuLink.KIND_SAME_SWITCH,
    nvml.NVML_TOPOLOGY_HOSTBRIDGE: pb.GpuLink.KIND_SAME_CPU,
    nvml.NVML_TOPOLOGY_NODE: pb.GpuLink.KIND_SAME_CPU,
    nvml.NVML_TOPOLOGY_SYSTEM: pb.GpuLink.KIND_CROSS_CPU,
}


@dataclass(frozen=True, slots=True)
class Reading:
    sample: pb.GpuSample
    reason: str = ""  # why the GPU is not healthy


def _ask(query: Callable[..., Any], *arguments: Any, **options: Any) -> Any:
    """None if this platform does not offer the value."""
    try:
        return query(*arguments, **options)
    except nvml.NVMLError as error:
        if error.value in _UNAVAILABLE:
            return None
        raise


def _memory(handle: Any) -> Any:
    """The newer query, because the older one counts what the driver reserves as used."""
    memory = _ask(nvml.nvmlDeviceGetMemoryInfo, handle, version=nvml.nvmlMemory_v2)
    return memory if memory is not None else _ask(nvml.nvmlDeviceGetMemoryInfo, handle)


def _cuda() -> int | None:
    """NVML asks libcuda, which a container has only with the capability "compute"."""
    try:
        version: int | None = _ask(nvml.nvmlSystemGetCudaDriverVersion_v2)
    except nvml.NVMLError as error:
        log.warning("the CUDA version is not available", extra={"reason": str(error)})
        return None
    return version


class Source(Protocol):
    """Where the agent gets its GPUs from: NVML, or a simulation."""

    def discover(self) -> tuple[list[pb.Gpu], list[pb.GpuLink]]: ...
    def read(self, uuids: Sequence[str], temperature_limit: float) -> list[Reading]: ...


class Gpus:
    def __init__(self) -> None:
        self._ready = self._warned = False
        self._start_again = False
        self._hot: set[str] = set()

    def discover(self) -> tuple[list[pb.Gpu], list[pb.GpuLink]]:
        """Raises NVMLError if the driver fails as a whole. A machine without driver has no GPUs."""
        if not self._start():
            return [], []
        driver, cuda = _ask(nvml.nvmlSystemGetDriverVersion) or "", _cuda()
        found, handles = [], {}
        for index in range(nvml.nvmlDeviceGetCount()):
            try:
                handle = nvml.nvmlDeviceGetHandleByIndex(index)
                memory = _memory(handle)
                gpu = pb.Gpu(
                    uuid=nvml.nvmlDeviceGetUUID(handle),
                    index=index,
                    model=nvml.nvmlDeviceGetName(handle),
                    architecture=_ARCHITECTURES.get(_ask(nvml.nvmlDeviceGetArchitecture, handle), ""),
                    memory_total_bytes=memory.total if memory else 0,
                    driver_version=driver,
                    cuda_version=f"{cuda // 1000}.{cuda % 1000 // 10}" if cuda else "",
                )
            except nvml.NVMLError as error:  # one broken card must not hide the others
                log.warning("a GPU cannot be read", extra={"index": index, "reason": str(error)})
                continue
            found.append(gpu)
            handles[index] = handle
        links = []
        for a, b in combinations(handles, 2):
            if (kind := _link(handles[a], handles[b])) is not None:
                links.append(pb.GpuLink(gpu_a=a, gpu_b=b, kind=kind))
        return found, links

    def read(self, uuids: Sequence[str], temperature_limit: float) -> list[Reading]:
        """One reading for each of these GPUs, also for one that has disappeared."""
        try:
            started = self._start()
            reason = "the driver is gone"
        except nvml.NVMLError as error:
            started, reason = False, str(error)
        if not started:
            return [Reading(pb.GpuSample(uuid=uuid, health=UNHEALTHY), reason) for uuid in uuids]
        readings = [self._read(uuid, temperature_limit) for uuid in uuids]
        failed = any(r.sample.health != HEALTHY and r.sample.uuid not in self._hot for r in readings)
        if failed or self._start_again:
            self._stop()  # after a reset of the driver, only a new start of NVML sees the GPU again
        return readings

    def _read(self, uuid: str, limit: float) -> Reading:
        sample = pb.GpuSample(uuid=uuid, health=HEALTHY)
        try:
            handle = nvml.nvmlDeviceGetHandleByUUID(uuid)
            if (memory := _memory(handle)) is not None:
                sample.memory_used_bytes = memory.used
            if (percent := self._utilization(handle)) is not None:
                sample.utilization_pct = percent
            heat = _ask(nvml.nvmlDeviceGetTemperature, handle, nvml.NVML_TEMPERATURE_GPU)
            if heat is not None:
                sample.temperature_c = heat
            if (milliwatts := _ask(nvml.nvmlDeviceGetPowerUsage, handle)) is not None:
                sample.power_watts = milliwatts / 1000
            errors = _ask(
                nvml.nvmlDeviceGetTotalEccErrors,
                handle,
                nvml.NVML_MEMORY_ERROR_TYPE_UNCORRECTED,
                nvml.NVML_VOLATILE_ECC,
            )
            if errors is not None:
                sample.uncorrectable_ecc_errors = errors
        except nvml.NVMLError as error:
            self._hot.discard(uuid)
            sample.health = MISSING if error.value in _GONE else UNHEALTHY
            return Reading(sample, str(error))
        if heat is not None and heat > limit - (COOLER if uuid in self._hot else 0):
            self._hot.add(uuid)
            sample.health = UNHEALTHY
            return Reading(sample, f"{heat} degrees, the limit is {limit:g}")
        self._hot.discard(uuid)
        if errors:
            sample.health = UNHEALTHY
            return Reading(sample, f"{errors} memory errors that cannot be corrected")
        return Reading(sample)

    def _utilization(self, handle: Any) -> float | None:
        """While a laptop GPU saves power, its driver answers this query with "unknown error", often until
        NVML starts again. A GPU that is really broken fails in the other queries too."""
        try:
            use = _ask(nvml.nvmlDeviceGetUtilizationRates, handle)
        except nvml.NVMLError as error:
            if error.value != nvml.NVML_ERROR_UNKNOWN:
                raise
            self._start_again = True
            return None
        return use.gpu if use is not None else None

    def _start(self) -> bool:
        if self._ready:
            return True
        try:
            nvml.nvmlInit()
        except nvml.NVMLError as error:
            if error.value not in (nvml.NVML_ERROR_LIBRARY_NOT_FOUND, nvml.NVML_ERROR_DRIVER_NOT_LOADED):
                raise
            if not self._warned:
                log.info("no NVIDIA driver on this machine", extra={"reason": str(error)})
            self._warned = True
            return False
        self._ready = True
        return True

    def _stop(self) -> None:
        self._ready = self._start_again = False
        try:
            nvml.nvmlShutdown()
        except nvml.NVMLError as error:
            log.info("NVML did not stop", extra={"reason": str(error)})


def _link(a: Any, b: Any) -> pb.GpuLink.Kind | None:
    try:
        if (
            _ask(nvml.nvmlDeviceGetP2PStatus, a, b, nvml.NVML_P2P_CAPS_INDEX_NVLINK)
            == nvml.NVML_P2P_STATUS_OK
        ):
            return pb.GpuLink.KIND_NVLINK
        return _LINKS.get(_ask(nvml.nvmlDeviceGetTopologyCommonAncestor, a, b))
    except nvml.NVMLError:
        return None
