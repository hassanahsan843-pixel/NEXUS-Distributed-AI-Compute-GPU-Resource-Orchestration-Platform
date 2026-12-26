"""Rules for bootstrap tokens and for nodes that fall silent, and the events of nodes. No input or output."""

import hashlib
import secrets
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from nexus.platform.events import EventData

TOKEN_LIFE = timedelta(hours=1)
NodeState = Literal["REGISTERING", "READY", "SUSPECT", "LOST", "DRAINING", "REMOVED"]
GpuHealth = Literal["HEALTHY", "DEGRADED", "UNHEALTHY", "MISSING"]
MASS_WINDOW = timedelta(seconds=60)
MASS_LEAST = 3  # one or two silent nodes are no mass, even if there are no others


class NodeRegistered(EventData, type="node.registered.v1", topic="nexus.nodes"):
    pool_id: UUID
    hostname: str
    simulated: bool
    cpu_total_millis: int
    memory_total_bytes: int


class NodeStateChanged(EventData, type="node.state_changed.v1", topic="nexus.nodes"):
    from_state: NodeState
    to_state: NodeState


class GpuHealthChanged(EventData, type="gpu.health_changed.v1", topic="nexus.nodes"):
    node_id: UUID
    uuid: str
    from_health: GpuHealth
    to_health: GpuHealth
    reason: str


def new_token() -> str:
    return f"nxb_{secrets.token_urlsafe(32)}"


def hash_token(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


@dataclass(frozen=True, slots=True)
class Watched:
    id: UUID
    state: NodeState
    heard: datetime  # last heartbeat


def mass_loss(nodes: Sequence[Watched], silent: Sequence[Watched]) -> set[UUID]:
    """Nodes that fell silent together: more than half of all within one minute. The fault is then more likely
    on this side, and to recover their jobs would make things worse. It ends when they are heard again."""
    ordered = sorted(silent, key=lambda n: n.heard)
    found: set[UUID] = set()
    start = 0
    for end, node in enumerate(ordered):
        while node.heard - ordered[start].heard > MASS_WINDOW:
            start += 1
        group = ordered[start : end + 1]
        if len(group) >= MASS_LEAST and len(group) * 2 > len(nodes):
            found |= {n.id for n in group}
    return found


def judge_silence(
    nodes: Sequence[Watched], now: datetime, since: datetime, suspect: timedelta, lost: timedelta
) -> tuple[list[tuple[Watched, NodeState]], set[UUID]]:
    """The next state of silent nodes, and those that stay as they are because too many are silent.

    `since`: from when on heartbeats could be stored without interruption. Silence before that proves nothing.
    """
    silence = {n.id: now - max(n.heard, since) for n in nodes}
    held = mass_loss(nodes, [n for n in nodes if silence[n.id] >= suspect])
    changes: list[tuple[Watched, NodeState]] = []
    for node in nodes:
        if node.state == "READY" and silence[node.id] >= suspect:
            changes.append((node, "SUSPECT"))
        elif node.state in ("SUSPECT", "DRAINING") and silence[node.id] >= lost and node.id not in held:
            changes.append((node, "LOST"))
    return changes, held


@dataclass(frozen=True, slots=True)
class Need:
    """What a job asks for, per node."""

    nodes: int
    cpu_millis: int
    memory_bytes: int
    gpus: int
    gpu_models: frozenset[str] = frozenset()  # empty: any
    gpu_memory_bytes: int | None = None


@dataclass(frozen=True, slots=True)
class Machine:
    available: bool  # ready and not cordoned
    cpu_millis: int
    cpu_free: int
    memory_bytes: int
    memory_free: int
    gpus: tuple[tuple[str, int, bool], ...]  # model, memory, free and healthy

    def models(self, need: Need, *, now: bool) -> set[str]:
        """The models of which it has enough suitable GPUs. All GPUs of a job are of one model."""
        count = Counter(
            model
            for model, memory, free in self.gpus
            if (free or not now)
            and (not need.gpu_models or model in need.gpu_models)
            and memory >= (need.gpu_memory_bytes or 0)
        )
        return {model for model, found in count.items() if found >= need.gpus}


Fit = Literal["NOW", "LATER", "NEVER"]


def judge_fit(need: Need, machines: Sequence[Machine]) -> tuple[Fit, list[tuple[str, str]]]:
    """Whether the job could run, and for NEVER the fields that prevent it."""

    def enough(found: Sequence[Machine], *, now: bool) -> bool:
        if not need.gpus:
            return len(found) >= need.nodes
        count = Counter(model for m in found for model in m.models(need, now=now))
        return any(nodes >= need.nodes for nodes in count.values())

    free = [m for m in machines if m.available and m.cpu_free >= need.cpu_millis]
    if enough([m for m in free if m.memory_free >= need.memory_bytes], now=True):
        return "NOW", []
    cpu = [m for m in machines if m.cpu_millis >= need.cpu_millis]
    memory = [m for m in machines if m.memory_bytes >= need.memory_bytes]
    if enough([m for m in cpu if m.memory_bytes >= need.memory_bytes], now=False):
        return "LATER", []
    if len(machines) < need.nodes:
        field = "distributed.nodes" if need.nodes > 1 else "resources"
        return "NEVER", [(field, f"The cluster has {len(machines)} nodes")]
    where = "No node is" if need.nodes == 1 else f"Fewer than {need.nodes} nodes are"
    reasons = []
    if len(cpu) < need.nodes:
        reasons.append(("resources.cpu", f"{where} large enough"))
    if len(memory) < need.nodes:
        reasons.append(("resources.memory", f"{where} large enough"))
    if need.gpus and not enough(machines, now=False):
        reasons.append(("resources.gpu", f"{where} equipped with that many GPUs of one suitable model"))
    return "NEVER", reasons or [("resources", f"{where} large enough for all of it together")]
