"""Common start and stop of the three processes."""

import asyncio
import logging
import signal
import sys
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta

import uvicorn
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.gateway.agents import AgentServer
from nexus.gateway.api import install_api
from nexus.gateway.app import create_app
from nexus.platform.config import Service, Settings, load_settings
from nexus.platform.database import create_engine, ping
from nexus.platform.health import Check, Health
from nexus.platform.logging import configure_logging
from nexus.platform.loops import Loop
from nexus.platform.ratelimit import RateLimiter, connect
from nexus.platform.uow import UnitOfWork
from nexus.resource.certificates import CertificateAuthority
from nexus.resource.service import Nodes

log = logging.getLogger(__name__)
WARN_BEFORE = timedelta(days=60)
LoopFactory = Callable[[AsyncEngine, Settings], Sequence[Loop]]


def _authority(settings: Settings) -> CertificateAuthority | None:
    if settings.service != "api" or not settings.agent_ca_file or not settings.agent_ca_key_file:
        return None
    authority = CertificateAuthority.load(settings.agent_ca_file, settings.agent_ca_key_file)
    if authority.not_after - datetime.now(UTC) < WARN_BEFORE:
        log.warning("the agent CA ends soon", extra={"not_after": authority.not_after.isoformat()})
    return authority


async def serve(settings: Settings, loop_factory: LoopFactory) -> None:
    authority = _authority(settings)
    engine = create_engine(settings)
    loops = loop_factory(engine, settings)
    ready: dict[str, Check] = {"database": lambda: ping(engine)}
    system = limiter = agents = live = None
    if settings.service == "api" and settings.redis_url:
        system = login = create_engine(settings, system=True)
        ready["login_database"] = lambda: ping(login)
        # Redis is not checked: without it the limits apply per process (ADR-0020).
        limiter = RateLimiter(connect(settings.redis_url.get_secret_value()))
    health = Health(
        ready=ready,
        alive={loop.name: lambda loop=loop: loop.is_fresh(settings.loop_stale_seconds) for loop in loops},
        timeout=settings.readiness_timeout_seconds,
    )
    app = create_app(health=health, engine=engine)
    if system and limiter:
        live = install_api(app, settings, engine, system, limiter)
        live.start()
        if authority:
            agents = AgentServer(
                Nodes(UnitOfWork(system), authority),
                authority,
                limiter,
                [name.strip() for name in settings.agent_server_names.split(",")],
                settings.host,
                settings.agent_port,
                settings.agent_bootstrap_port,
            )
            await agents.start()
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host=settings.host,
            port=settings.port,
            log_config=None,
            ws="websockets-sansio",
            ws_max_size=16 * 1024,
            ws_ping_interval=20,  # a connection without an answer for 20 s is closed
            ws_ping_timeout=20,
            access_log=False,
            server_header=False,
            # Rate limits and the audit log need the address of the person, not that of the console.
            proxy_headers=bool(settings.trusted_proxies),
            forwarded_allow_ips=settings.trusted_proxies,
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
        if agents:
            await agents.stop()
        if live:
            await live.stop()
        if tasks:
            _, unfinished = await asyncio.wait(tasks, timeout=settings.shutdown_grace_seconds)
            for task in unfinished:
                log.warning("loop did not stop in time", extra={"loop": task.get_name()})
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        await engine.dispose()
        if system and limiter:
            await system.dispose()
            await limiter.close()
        log.info("process stopped")


def run(service: Service, loops: LoopFactory = lambda *_: ()) -> None:
    settings = load_settings(service)
    configure_logging(service, settings.log_level)

    async def main() -> None:
        await serve(settings, loops)

    try:
        asyncio.run(main())
    except ValueError as error:  # the files of the CA are read after the settings
        print(f"configuration error: {error}", file=sys.stderr)
        raise SystemExit(2) from None
