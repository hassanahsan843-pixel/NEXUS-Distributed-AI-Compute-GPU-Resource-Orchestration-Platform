"""Liveness: is this process stuck? Readiness: do the things it depends on answer?"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping

log = logging.getLogger(__name__)
Check = Callable[[], Awaitable[None]]


class Health:
    def __init__(
        self, *, ready: Mapping[str, Check], alive: Mapping[str, Callable[[], bool]], timeout: float
    ) -> None:
        self._ready, self._alive, self._timeout = dict(ready), dict(alive), timeout

    def liveness(self) -> dict[str, bool]:
        """Never asks a dependency: restarting this process would not repair the database."""
        return {name: check() for name, check in self._alive.items()}

    async def readiness(self) -> dict[str, bool]:
        results = await asyncio.gather(*(self._run(name, check) for name, check in self._ready.items()))
        return dict(zip(self._ready, results, strict=True))

    async def _run(self, name: str, check: Check) -> bool:
        try:
            async with asyncio.timeout(self._timeout):
                await check()
        except Exception as error:
            log.warning("readiness check failed", extra={"check": name, "error": type(error).__name__})
            return False
        return True
