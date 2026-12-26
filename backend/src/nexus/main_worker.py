"""Process `worker`: delivers events, checks jobs, watches the nodes and does daily work."""

from collections.abc import Sequence
from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.gateway.process import run
from nexus.job.service import VALIDATOR
from nexus.platform.config import Settings
from nexus.platform.housekeeping import housekeeping
from nexus.platform.live import Announcer
from nexus.platform.loops import Loop
from nexus.platform.ratelimit import connect
from nexus.platform.relay import Consumer, Relay
from nexus.platform.uow import UnitOfWork
from nexus.resource.service import Liveness

CONSUMERS: Sequence[Consumer] = (VALIDATOR,)


def loops(engine: AsyncEngine, settings: Settings) -> Sequence[Loop]:
    assert settings.redis_url is not None  # noqa: S101  guaranteed by the validator
    announcer = Announcer(connect(settings.redis_url.get_secret_value()))
    relay = Relay(engine, CONSUMERS, announcer)

    async def deliver() -> None:
        await relay.listen(outbox.wake)
        await relay.round()

    async def close() -> None:
        await relay.close()
        await announcer.close()

    outbox = Loop("outbox", 1, deliver, close)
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
