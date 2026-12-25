"""Builds the HTTP application. The scheduler and worker use it for their health endpoints only."""

from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.gateway import problems
from nexus.gateway.body import BodyLimitMiddleware
from nexus.gateway.tracing import TraceMiddleware
from nexus.platform.errors import FieldError, NotReady
from nexus.platform.health import Health
from nexus.platform.http import problems as problem_answers


class HealthStatus(BaseModel):
    status: Literal["ok", "degraded", "unavailable"]
    checks: dict[str, bool]


def _report(checks: Mapping[str, bool], code: str) -> HealthStatus:
    failed = [FieldError(name, code, "No answer in time") for name, ok in checks.items() if not ok]
    if failed:
        raise NotReady(errors=failed)
    return HealthStatus(status="ok", checks=dict(checks))


def create_app(*, health: Health, engine: AsyncEngine) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        await engine.dispose()

    app = FastAPI(title="NEXUS API", version="1.0.0", lifespan=lifespan, docs_url=None, redoc_url=None)
    problems.install(app)
    app.add_middleware(BodyLimitMiddleware)
    app.add_middleware(TraceMiddleware)  # added last, so it is the outermost
    unavailable = problem_answers(503)

    @app.get(
        "/healthz",
        operation_id="liveness",
        tags=["Health"],
        summary="Process is alive",
        responses=unavailable,
    )
    async def healthz() -> HealthStatus:
        return _report(health.liveness(), "LOOP_STALE")

    @app.get(
        "/readyz",
        operation_id="readiness",
        tags=["Health"],
        summary="Process can serve requests",
        responses=unavailable,
    )
    async def readyz() -> HealthStatus:
        return _report(await health.readiness(), "DEPENDENCY_UNAVAILABLE")

    return app
