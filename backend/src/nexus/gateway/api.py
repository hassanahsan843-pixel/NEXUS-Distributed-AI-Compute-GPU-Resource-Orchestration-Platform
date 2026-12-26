"""The API under /api/v1: connects the modules and checks every request before an endpoint runs."""

from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Request
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.gateway.live import Live
from nexus.identity.router import create_key_router
from nexus.identity.router import create_router as identity_router
from nexus.identity.service import Identity
from nexus.identity.tokens import Tokens
from nexus.job.router import create_router as job_router
from nexus.job.service import Jobs
from nexus.monitoring.router import create_router as monitoring_router
from nexus.monitoring.service import Monitoring
from nexus.organization.router import create_router as organization_router
from nexus.organization.service import Organizations
from nexus.platform.config import Settings
from nexus.platform.errors import (
    NotAuthenticated,
    NotFound,
    NotPermitted,
    PasswordChangeRequired,
    ScopeMissing,
)
from nexus.platform.http import client_of
from nexus.platform.logging import log_context
from nexus.platform.ratelimit import Limit, RateLimiter
from nexus.platform.uow import UnitOfWork
from nexus.queue.router import create_router as queue_router
from nexus.queue.service import Queues
from nexus.resource.router import create_router as resource_router
from nexus.resource.service import Hardware, Pools

PREFIX = "/api/v1"
_LOGIN = Limit("login-address", 10, alone=3)
# Operations without a login, with their limit per address. Everything else needs one, also a new endpoint.
PUBLIC = {"register": _LOGIN, "login": _LOGIN, "refreshToken": Limit("refresh-address", 60)}
READS, CHANGES = Limit("reads", 600), Limit("changes", 120)
WITH_TEMPORARY_PASSWORD = {"getMe", "changePassword", "logout"}


def _uuid(value: str) -> UUID:
    try:
        return UUID(value)
    except ValueError:
        raise NotFound from None


def install_api(
    app: FastAPI, settings: Settings, engine: AsyncEngine, system: AsyncEngine, limiter: RateLimiter
) -> Live:
    if settings.jwt_private_key is None or settings.redis_url is None:
        raise ValueError("the api needs a signing key and Redis")
    previous = settings.jwt_previous_key
    tokens = Tokens(
        settings.jwt_private_key.get_secret_value(), previous.get_secret_value() if previous else None
    )
    own, every = UnitOfWork(engine), UnitOfWork(system)
    identity = Identity(own, every, tokens, limiter)

    async def guard(request: Request) -> AsyncIterator[None]:
        route = request.scope.get("route")
        operation = getattr(route, "operation_id", None)
        if operation in PUBLIC:
            await limiter.check(PUBLIC[operation], request.client.host if request.client else "unknown")
            yield
            return
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() == "bearer" and token:
            principal = await identity.authenticate(token.strip())
        elif key := request.headers.get("x-api-key"):
            principal = await identity.authenticate_key(key)
        else:
            raise NotAuthenticated
        request.state.principal = principal
        await limiter.check(
            READS if request.method == "GET" else CHANGES, str(principal.key_id or principal.user_id)
        )
        if principal.must_change_password and operation not in WITH_TEMPORARY_PASSWORD:
            raise PasswordChangeRequired
        client, name = client_of(request), f"{request.method} {getattr(route, 'path', '')}"
        # Without a declared permission nobody gets in. Whether it covers the object is checked later,
        # by the service.
        permission = (getattr(route, "openapi_extra", None) or {}).get("x-permission", "none")
        try:
            if (chosen := request.headers.get("x-org-id")) is not None:
                principal = await identity.enter(principal, _uuid(chosen), client, name)
                request.state.principal = principal
            if principal.key_id and permission == "self" and operation != "getMe":
                raise NotPermitted("This needs a login, not an API key")
            if principal.key_id and permission != "self" and permission not in principal.scopes:
                raise ScopeMissing(f"This needs the scope {permission}")
            if permission != "self" and not principal.scope(permission):
                raise NotPermitted(f"This needs the permission {permission}")
            with log_context(org_id=str(principal.org_id) if principal.org_id else None):
                yield
        except NotPermitted:
            await identity.refused(principal, client, name, permission)
            raise

    api = APIRouter(prefix=PREFIX, dependencies=[Depends(guard)])
    api.include_router(identity_router(identity))
    api.include_router(create_key_router(identity))
    api.include_router(organization_router(Organizations(own, every)))
    hardware, jobs = Hardware(own, every), Jobs(own, limiter)
    api.include_router(resource_router(Pools(own, every), hardware))
    api.include_router(queue_router(Queues(own)))
    api.include_router(job_router(jobs))
    api.include_router(monitoring_router(Monitoring(hardware, jobs)))
    live = Live(
        identity,
        limiter,
        settings.redis_url.get_secret_value(),
        {"job": jobs.get, "node": hardware.node},
    )
    live.install(app, api, PREFIX)
    app.include_router(api)

    generate = app.openapi

    def openapi() -> dict[str, Any]:
        """Without a body there is no 422: a wrong query is 400 and a wrong ID is 404 (problems.py)."""
        document = generate()
        for path in document["paths"].values():
            for operation in path.values():
                if "requestBody" not in operation:
                    operation["responses"].pop("422", None)
        return document

    app.openapi = openapi  # type: ignore[method-assign]
    return live
