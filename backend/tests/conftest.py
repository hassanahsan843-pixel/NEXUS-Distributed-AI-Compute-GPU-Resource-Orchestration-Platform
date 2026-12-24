import os
from collections.abc import AsyncIterator, Callable

import httpx
import pytest
from fastapi import FastAPI

from nexus.gateway.app import create_app
from nexus.platform.config import Settings
from nexus.platform.database import create_engine
from nexus.platform.health import Check, Health

URL = "postgresql+asyncpg://u:long-enough@127.0.0.1:1/nexus"
AppFactory = Callable[..., FastAPI]


@pytest.fixture(autouse=True)
def _no_nexus_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in list(os.environ):
        if name.startswith("NEXUS_"):
            monkeypatch.delenv(name)


async def _fine() -> None:
    pass


@pytest.fixture
def make_app() -> AppFactory:
    def make(ready: dict[str, Check] | None = None, alive: Callable[[], bool] = lambda: True) -> FastAPI:
        engine = create_engine(Settings(service="api", database_url=URL))  # type: ignore[arg-type]
        health = Health(ready=ready or {"database": _fine}, alive={"loop": alive}, timeout=0.05)
        return create_app(health=health, engine=engine)

    return make


@pytest.fixture
async def client(make_app: AppFactory) -> AsyncIterator[httpx.AsyncClient]:
    async with connect(make_app()) as c:
        yield c


def connect(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test")
