"""Common start and stop of the three processes."""

import asyncio
import logging
import signal
from collections.abc import Callable, Sequence

import uvicorn
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.gateway.app import create_app
from nexus.platform.config import Service, Settings, load_settings
from nexus.platform.database import create_engine, ping
from nexus.platform.health import Health
from nexus.platform.logging import configure_logging
from nexus.platform.loops import Loop

log = logging.getLogger(__name__)
LoopFactory = Callable[[AsyncEngine], Sequence[Loop]]


async def serve(settings: Settings, loop_factory: LoopFactory) -> None:
    engine = create_engine(settings)
    loops = loop_factory(engine)
    health = Health(
        ready={"database": lambda: ping(engine)},
        alive={loop.name: lambda loop=loop: loop.is_fresh(settings.loop_stale_seconds) for loop in loops},
        timeout=settings.readiness_timeout_seconds,
    )
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(health=health, engine=engine),
            host=settings.host,
            port=settings.port,
            log_config=None,
            access_log=False,
            server_header=False,
            timeout_graceful_shutdown=settings.shutdown_grace_seconds,
        )
    )
    # uvicorn repeats the signal after it has stopped. Without a handler, SIGTERM would end the process there,
    # before the loops have finished their round.
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda *_: None)
    tasks = [asyncio.create_task(loop.run(), name=loop.name) for loop in loops]
    log.info("process started", extra={"environment": settings.environment, "loops": [x.name for x in loops]})
    try:
        await server.serve()  # returns after SIGTERM or SIGINT
    finally:
        for loop in loops:
            loop.stop()
        if tasks:
            _, unfinished = await asyncio.wait(tasks, timeout=settings.shutdown_grace_seconds)
            for task in unfinished:
                log.warning("loop did not stop in time", extra={"loop": task.get_name()})
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        await engine.dispose()
        log.info("process stopped")


def run(service: Service, loops: LoopFactory = lambda _: ()) -> None:
    settings = load_settings(service)
    configure_logging(service, settings.log_level)

    async def main() -> None:
        await serve(settings, loops)

    asyncio.run(main())
