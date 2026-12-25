"""Reports that the control plane has not confirmed yet. They are sent again after a reconnection."""

import asyncio
import logging
from collections import deque
from collections.abc import Callable

from nexus_agent import worker_pb2 as pb

log = logging.getLogger(__name__)


class Buffer:
    """Limited in number and size. If it is full, the oldest measurements go first. Status messages, for
    example the end of a container, are never dropped: they are few, and each one is needed."""

    def __init__(self, most: int = 10_000, most_bytes: int = 20 * 2**20) -> None:
        self._most, self._most_bytes = most, most_bytes
        self._waiting: dict[int, tuple[pb.AgentMessage, int]] = {}  # by sequence, ascending
        self._measurements: deque[int] = deque()
        self._last = self._size = self.dropped = 0
        self.changed = asyncio.Event()

    def __len__(self) -> int:
        return len(self._waiting)

    def add(self, build: Callable[[int], pb.AgentMessage]) -> None:
        self._last += 1
        message = build(self._last)
        size = message.ByteSize()
        self._waiting[self._last] = message, size
        self._size += size
        if message.WhichOneof("body") == "heartbeat":
            self._measurements.append(self._last)
        while self._measurements and (len(self) > self._most or self._size > self._most_bytes):
            if self._remove(self._measurements.popleft()):
                if self.dropped == 0:
                    log.warning("the buffer is full, old measurements are dropped")
                self.dropped += 1
        self.changed.set()

    def confirm(self, sequence: int) -> None:
        """Everything up to this number is stored in the control plane."""
        while self._waiting and (first := next(iter(self._waiting))) <= sequence:
            self._remove(first)
        while self._measurements and self._measurements[0] <= sequence:
            self._measurements.popleft()

    def after(self, sequence: int) -> list[tuple[int, pb.AgentMessage]]:
        """What a connection that has sent everything up to this number still has to send."""
        found = []
        for number in reversed(self._waiting):
            if number <= sequence:
                break
            found.append((number, self._waiting[number][0]))
        return found[::-1]

    def _remove(self, sequence: int) -> bool:
        entry = self._waiting.pop(sequence, None)
        self._size -= entry[1] if entry else 0
        return entry is not None
