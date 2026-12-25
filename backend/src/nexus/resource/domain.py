"""Rules for bootstrap tokens and for nodes that fall silent, and the events of nodes. No input or output."""

import hashlib
import secrets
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
