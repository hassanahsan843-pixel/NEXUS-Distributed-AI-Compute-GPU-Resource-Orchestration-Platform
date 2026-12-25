"""Periodic work of the scheduler and worker processes."""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable

log = logging.getLogger(__name__)


class Loop:
    """Runs `work` again and again. An error is logged and the next round still happens."""

    def __init__(
        self,
        name: str,
        interval: float,
        work: Callable[[], Awaitable[None]],
        close: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        self.name, self._interval, self._work, self._close = name, interval, work, close
        self._last_round = time.monotonic()
        self._stopping = asyncio.Event()
        self._wake = asyncio.Event()

    def is_fresh(self, stale_after: float) -> bool:
        return time.monotonic() - self._last_round <= self._interval + stale_after

    def stop(self) -> None:
        """The current round is finished first."""
        self._stopping.set()
        self._wake.set()

    def wake(self) -> None:
        """Starts the next round now instead of after the interval."""
        self._wake.set()

    async def run(self) -> None:
        while not self._stopping.is_set():
            self._wake.clear()  # before the work: a call during the round leads to another round
            try:
                await self._work()
            except Exception:
                log.exception("loop round failed", extra={"loop": self.name})
            self._last_round = time.monotonic()
            try:
                async with asyncio.timeout(self._interval):
                    await self._wake.wait()
            except TimeoutError:
                pass
        if self._close:
            await self._close()
