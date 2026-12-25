"""Periodic work of the scheduler and worker processes."""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable

log = logging.getLogger(__name__)


class Loop:
    """Runs `work` again and again. An error is logged and the next round still happens."""

    def __init__(self, name: str, interval: float, work: Callable[[], Awaitable[None]]) -> None:
        self.name, self._interval, self._work = name, interval, work
        self._last_round = time.monotonic()
        self._stopping = asyncio.Event()

    def is_fresh(self, stale_after: float) -> bool:
        return time.monotonic() - self._last_round <= stale_after

    def stop(self) -> None:
        """The current round is finished first."""
        self._stopping.set()

    async def run(self) -> None:
        while not self._stopping.is_set():
            try:
                await self._work()
            except Exception:
                log.exception("loop round failed", extra={"loop": self.name})
            self._last_round = time.monotonic()
            try:
                async with asyncio.timeout(self._interval):
                    await self._stopping.wait()
            except TimeoutError:
                pass
