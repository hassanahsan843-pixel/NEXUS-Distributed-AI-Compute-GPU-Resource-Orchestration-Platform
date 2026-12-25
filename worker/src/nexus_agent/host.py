"""CPU, memory, disk and network of this machine."""

import ipaddress
import socket
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import psutil

from nexus_agent import worker_pb2 as pb
from nexus_agent.config import Config

MIB = 2**20
MOST_NETWORKS = 64  # the control plane refuses more


@dataclass(frozen=True, slots=True)
class HostSample:
    memory_available_bytes: int
    disk_free_bytes: int
    cpu_utilization_pct: float


class Machine(Protocol):
    """This module, or a simulated machine."""

    def inventory(self, config: Config) -> pb.Inventory: ...
    def sample(self, config: Config) -> HostSample: ...


def networks(system: Path = Path("/sys/class/net")) -> list[pb.NetworkInterface]:
    """Interfaces that are up and have an address. This leaves out the many that containers bring."""
    found, states = [], psutil.net_if_stats()
    for name, addresses in sorted(psutil.net_if_addrs().items()):
        state, usable = states.get(name), []
        for one in addresses:
            if one.family in (socket.AF_INET, socket.AF_INET6):
                address = ipaddress.ip_address(one.address.partition("%")[0])
                if not address.is_loopback and not address.is_link_local:
                    usable.append(address)
        if state is None or not state.isup or not usable:
            continue
        found.append(
            pb.NetworkInterface(
                name=name,
                address=str(min(usable, key=lambda a: a.version)),
                speed_mbps=state.speed or None,  # psutil says 0 for "unknown"
                rdma=(system / name / "device/infiniband").exists(),
            )
        )
    return found[:MOST_NETWORKS]


def allocatable(config: Config, cpu_millis: int, memory_bytes: int) -> tuple[int, int]:
    """What is left for jobs."""
    return (
        max(0, cpu_millis - config.reserved_cpu_millis),
        max(0, memory_bytes - config.reserved_memory_mib * MIB),
    )


def inventory(config: Config) -> pb.Inventory:
    cpu, memory = (psutil.cpu_count() or 1) * 1000, psutil.virtual_memory().total
    cpu_for_jobs, memory_for_jobs = allocatable(config, cpu, memory)
    return pb.Inventory(
        hostname=config.hostname,
        kubernetes_node_name=config.kubernetes_node_name,
        cpu_total_millis=cpu,
        cpu_allocatable_millis=cpu_for_jobs,
        memory_total_bytes=memory,
        memory_allocatable_bytes=memory_for_jobs,
        disk_total_bytes=psutil.disk_usage(str(config.state_dir)).total,
        networks=networks(),
        labels=dict(config.labels),
    )


def sample(config: Config) -> HostSample:
    """CPU use is the average since the call before, so the very first value means nothing."""
    return HostSample(
        psutil.virtual_memory().available,
        psutil.disk_usage(str(config.state_dir)).free,
        psutil.cpu_percent(interval=None),
    )
