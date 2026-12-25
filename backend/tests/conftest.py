import os
from collections.abc import AsyncIterator, Callable

import httpx
import pytest
from fastapi import FastAPI

from nexus.gateway.api import install_api
from nexus.gateway.app import create_app
from nexus.platform.config import Settings
from nexus.platform.database import create_engine
from nexus.platform.health import Check, Health
from nexus.platform.ratelimit import RateLimiter
from nexus.platform.ratelimit import connect as redis

URL = "postgresql+asyncpg://u:long-enough@127.0.0.1:1/nexus"
REDIS = "redis://127.0.0.1:1/0"  # nobody listens there
AppFactory = Callable[..., FastAPI]


@pytest.fixture(autouse=True)
def _no_nexus_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in list(os.environ):
        if name.startswith("NEXUS_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("NEXUS_REDIS_URL", REDIS)
    monkeypatch.setenv("NEXUS_JWT_PRIVATE_KEY", "1" * 64)
    monkeypatch.setenv("NEXUS_DATABASE_DIRECT_URL", URL)
    monkeypatch.setenv("NEXUS_AGENT_CA_FILE", "ca.crt")  # read only when the process starts
    monkeypatch.setenv("NEXUS_AGENT_CA_KEY_FILE", "ca.key")


async def _fine() -> None:
    pass


@pytest.fixture
def make_app() -> AppFactory:
    def make(ready: dict[str, Check] | None = None, alive: Callable[[], bool] = lambda: True) -> FastAPI:
        settings = Settings(service="api", database_url=URL)  # type: ignore[arg-type]
        engine = create_engine(settings)
        health = Health(ready=ready or {"database": _fine}, alive={"loop": alive}, timeout=0.05)
        app = create_app(health=health, engine=engine)
        install_api(app, settings, engine, create_engine(settings, system=True), RateLimiter(redis(REDIS)))
        return app

    return make


@pytest.fixture
async def client(make_app: AppFactory) -> AsyncIterator[httpx.AsyncClient]:
    async with connect(make_app()) as c:
        yield c


def connect(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test")
