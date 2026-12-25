"""Process `worker`: delivers events and does daily work. Modules add consumers and timers."""

from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.gateway.process import run
from nexus.platform.housekeeping import housekeeping
from nexus.platform.loops import Loop
from nexus.platform.relay import Consumer, Relay

CONSUMERS: Sequence[Consumer] = ()  # filled by the modules, from G1-T08


def loops(engine: AsyncEngine) -> Sequence[Loop]:
    relay = Relay(engine, CONSUMERS)

    async def deliver() -> None:
        await relay.listen(outbox.wake)
        await relay.round()

    outbox = Loop("outbox", 1, deliver, relay.close)
    return [outbox, Loop("housekeeping", 3600, lambda: housekeeping(engine))]


def main() -> None:
    run("worker", loops)


if __name__ == "__main__":
    main()
