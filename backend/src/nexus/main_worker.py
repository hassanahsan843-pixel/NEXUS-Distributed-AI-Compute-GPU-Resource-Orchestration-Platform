"""Process `worker`: delivers events, checks jobs, watches the nodes and does daily work."""

from collections.abc import Sequence
from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.gateway.process import run
from nexus.job.service import VALIDATOR
from nexus.platform.config import Settings
from nexus.platform.housekeeping import housekeeping
from nexus.platform.loops import Loop
from nexus.platform.relay import Consumer, Relay
from nexus.platform.uow import UnitOfWork
from nexus.resource.service import Liveness

CONSUMERS: Sequence[Consumer] = (VALIDATOR,)


def loops(engine: AsyncEngine, settings: Settings) -> Sequence[Loop]:
    relay = Relay(engine, CONSUMERS)

    async def deliver() -> None:
        await relay.listen(outbox.wake)
        await relay.round()

    outbox = Loop("outbox", 1, deliver, relay.close)
    liveness = Liveness(
        UnitOfWork(engine),
        timedelta(seconds=settings.node_suspect_seconds),
        timedelta(seconds=settings.node_lost_seconds),
    )
    return [
        outbox,
        Loop("liveness", 1, liveness.round),
        Loop("housekeeping", 3600, lambda: housekeeping(engine)),
    ]


def main() -> None:
    run("worker", loops)


if __name__ == "__main__":
    main()
