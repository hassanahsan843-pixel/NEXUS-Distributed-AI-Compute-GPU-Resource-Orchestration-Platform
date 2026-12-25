"""Simulated nodes: the real agent, several times in one process. Only the hardware is invented (FR-RES-09).

A cluster is a JSON list of node shapes in clusters/, or a file of your own. Nothing runs on these nodes, so
their GPUs report an idle card. Every node says that it is simulated, and its GPU UUIDs begin with SIM.
"""

import json
import random
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from ipaddress import IPv4Address
from itertools import combinations, cycle, islice
from pathlib import Path

from nexus_agent import worker_pb2 as pb
from nexus_agent.config import Config
from nexus_agent.gpus import HEALTHY, UNHEALTHY, Reading
from nexus_agent.host import HostSample, allocatable

CLUSTERS = Path(__file__).parent / "clusters"
FIRST_ADDRESS = IPv4Address("198.18.0.1")  # a range for tests, so that no real machine has it
MOST = 1000
REPORTS = 100_000  # of all nodes together that wait for the control plane, about 230 MiB


@dataclass(frozen=True, slots=True)
class Card:
    model: str
    architecture: str
    memory_bytes: int
    idle_watts: float


@dataclass(frozen=True, slots=True)
class Shape:
    nodes: int  # how many of this kind
    cpus: int
    memory_bytes: int
    disk_bytes: int
    network_mbps: int
    rdma: bool = False
    gpus: int = 0
    gpu: Card | None = None
    link: str = "SAME_CPU"
    labels: Mapping[str, str] = field(default_factory=dict)


class Machine:
    """Stands in for the operating system and for NVML."""

    def __init__(self, number: int, shape: Shape) -> None:
        self._number, self._shape = number, shape

    def inventory(self, config: Config) -> pb.Inventory:
        shape = self._shape
        cpu, memory = allocatable(config, shape.cpus * 1000, shape.memory_bytes)
        network = pb.NetworkInterface(
            name="eth0",
            address=str(FIRST_ADDRESS + self._number - 1),
            speed_mbps=shape.network_mbps,
            rdma=shape.rdma,
        )
        return pb.Inventory(
            hostname=config.hostname,
            cpu_total_millis=shape.cpus * 1000,
            cpu_allocatable_millis=cpu,
            memory_total_bytes=shape.memory_bytes,
            memory_allocatable_bytes=memory,
            disk_total_bytes=shape.disk_bytes,
            networks=[network],
            labels=dict(shape.labels) | dict(config.labels),
            simulated=True,
        )

    def sample(self, config: Config) -> HostSample:
        return HostSample(
            allocatable(config, 0, self._shape.memory_bytes)[1],
            self._shape.disk_bytes * 9 // 10,
            _about(1.5, 1),
        )


class Gpus:
    def __init__(self, hostname: str, shape: Shape) -> None:
        self._shape = shape
        # The same after every start, like the number in a real card.
        self._uuids = [
            f"SIM-{uuid.uuid5(uuid.NAMESPACE_DNS, f'{index}.{hostname}')}" for index in range(shape.gpus)
        ]

    def discover(self) -> tuple[list[pb.Gpu], list[pb.GpuLink]]:
        if (card := self._shape.gpu) is None:
            return [], []
        gpus = [
            pb.Gpu(
                uuid=one,
                index=index,
                model=card.model,
                architecture=card.architecture,
                memory_total_bytes=card.memory_bytes,
            )
            for index, one in enumerate(self._uuids)
        ]
        pairs = combinations(range(len(gpus)), 2)
        return gpus, [pb.GpuLink(gpu_a=a, gpu_b=b, kind=f"KIND_{self._shape.link}") for a, b in pairs]

    def read(self, uuids: Sequence[str], temperature_limit: float) -> list[Reading]:
        watts = self._shape.gpu.idle_watts if self._shape.gpu else 0
        readings = []
        for one in uuids:
            heat = round(_about(32, 2))
            hot = heat > temperature_limit
            sample = pb.GpuSample(
                uuid=one,
                health=UNHEALTHY if hot else HEALTHY,
                memory_used_bytes=0,
                utilization_pct=0,
                temperature_c=heat,
                power_watts=_about(watts, 2),
                uncorrectable_ecc_errors=0,
            )
            reason = f"{heat} degrees, the limit is {temperature_limit:g}" if hot else ""
            readings.append(Reading(sample, reason))
        return readings


@dataclass(frozen=True, slots=True)
class Node:
    config: Config
    machine: Machine
    gpus: Gpus


def nodes(env: Mapping[str, str], config: Config) -> list[Node]:
    """The nodes that the settings ask for. None: the agent is a real one. ValueError if they are wrong."""
    if not (cluster := env.get("NEXUS_AGENT_SIMULATED_CLUSTER", "").strip()):
        return []
    shapes = _load(cluster)
    wanted = env.get("NEXUS_AGENT_SIMULATED_NODES", "").strip() or str(len(shapes))
    if not re.fullmatch(r"\d{1,4}", wanted) or not 0 < int(wanted) <= MOST:
        raise ValueError(f"NEXUS_AGENT_SIMULATED_NODES must be a number from 1 to {MOST}")
    tokens = [token.strip() for token in config.token.split(",")]
    tokens += [""] * (int(wanted) - len(tokens))
    most = min(config.most_reports, REPORTS // int(wanted))
    made = []
    # More nodes than the cluster has: it repeats.
    for number, shape in enumerate(islice(cycle(shapes), int(wanted)), 1):
        name = f"{Path(cluster).stem}-{number:02}"
        own = replace(
            config,
            hostname=name,
            state_dir=config.state_dir / name,
            token=tokens[number - 1],
            most_reports=most,
        )
        made.append(Node(own, Machine(number, shape), Gpus(name, shape)))
    return made


def _load(cluster: str) -> list[Shape]:
    """One shape for each node."""
    file = Path(cluster) if cluster.endswith(".json") else CLUSTERS / f"{Path(cluster).name}.json"
    try:
        rows = json.loads(file.read_text(encoding="utf-8"))
        shapes = [Shape(**row | {"gpu": Card(**row["gpu"]) if row.get("gpu") else None}) for row in rows]
        for shape in shapes:
            if min(shape.nodes, shape.cpus, shape.memory_bytes, shape.disk_bytes, shape.network_mbps) < 1:
                raise ValueError("sizes must be at least 1")
            if (shape.gpu is None) != (shape.gpus == 0) or shape.gpus < 0:
                raise ValueError('"gpus" and "gpu" belong together')
            pb.GpuLink.Kind.Value(f"KIND_{shape.link}")
        if not shapes:
            raise ValueError("there are no nodes")
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        raise ValueError(f"NEXUS_AGENT_SIMULATED_CLUSTER: {file} cannot be used: {error}") from None
    return [shape for shape in shapes for _ in range(shape.nodes)]


def _about(value: float, spread: float) -> float:
    return round(random.uniform(value - spread, value + spread), 1)  # noqa: S311  not a secret
