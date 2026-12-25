"""The API under /api/v1: connects the modules and checks every request before an endpoint runs."""

from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, Request
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.identity.router import create_router
from nexus.identity.service import Identity
from nexus.identity.tokens import Tokens
from nexus.platform.config import Settings
from nexus.platform.errors import NotAuthenticated, PasswordChangeRequired
from nexus.platform.logging import log_context
from nexus.platform.ratelimit import Limit, RateLimiter
from nexus.platform.uow import UnitOfWork

PREFIX = "/api/v1"
_LOGIN = Limit("login-address", 10, alone=3)
# Operations without a login, with their limit per address. Everything else needs one, also a new endpoint.
PUBLIC = {"register": _LOGIN, "login": _LOGIN, "refreshToken": Limit("refresh-address", 60)}
READS, CHANGES = Limit("reads", 600), Limit("changes", 120)
WITH_TEMPORARY_PASSWORD = {"getMe", "changePassword", "logout"}


def install_api(
    app: FastAPI, settings: Settings, engine: AsyncEngine, system: AsyncEngine, limiter: RateLimiter
) -> None:
    if settings.jwt_private_key is None:
        raise ValueError("the api needs a signing key")
    previous = settings.jwt_previous_key
    tokens = Tokens(
        settings.jwt_private_key.get_secret_value(), previous.get_secret_value() if previous else None
    )
    identity = Identity(UnitOfWork(engine), UnitOfWork(system), tokens, limiter)

    async def guard(request: Request) -> AsyncIterator[None]:
        operation = getattr(request.scope.get("route"), "operation_id", None)
        if operation in PUBLIC:
            await limiter.check(PUBLIC[operation], request.client.host if request.client else "unknown")
            yield
            return
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not token:
            raise NotAuthenticated
        principal = await identity.authenticate(token.strip())
        request.state.principal = principal
        await limiter.check(READS if request.method == "GET" else CHANGES, str(principal.user_id))
        if principal.must_change_password and operation not in WITH_TEMPORARY_PASSWORD:
            raise PasswordChangeRequired
        with log_context(org_id=str(principal.org_id) if principal.org_id else None):
            yield

    api = APIRouter(prefix=PREFIX, dependencies=[Depends(guard)])
    api.include_router(create_router(identity))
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
