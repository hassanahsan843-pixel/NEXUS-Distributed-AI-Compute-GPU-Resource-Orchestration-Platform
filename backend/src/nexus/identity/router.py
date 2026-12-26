"""HTTP endpoints of accounts and sessions."""

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Cookie, Response

from nexus.identity.schemas import (
    ApiKey,
    ApiKeyCreate,
    ApiKeyCreated,
    ApiKeyPage,
    LoginRequest,
    Me,
    PasswordChange,
    RefreshRequest,
    RegisterRequest,
    Session,
    SessionPage,
    TokenResponse,
    User,
)
from nexus.identity.service import Grant, Identity
from nexus.platform.http import Caller, FromClient, Paging, RepeatKey, cursor_of, needs, problems

COOKIE = "nexus_refresh"
# Sent only to the login endpoints. Browsers accept Secure cookies from http://localhost.
COOKIE_OPTIONS: dict[str, Any] = {
    "path": "/api/v1/auth",
    "httponly": True,
    "secure": True,
    "samesite": "strict",
}


def _answer(response: Response, grant: Grant) -> TokenResponse:
    response.set_cookie(COOKIE, str(grant.refresh_token), max_age=grant.session_seconds, **COOKIE_OPTIONS)
    response.headers["Cache-Control"] = "no-store"
    return TokenResponse(access_token=grant.access_token, token_type="Bearer", expires_in=grant.expires_in)  # noqa: S106


def create_router(identity: Identity) -> APIRouter:
    router = APIRouter(tags=["Auth"])

    @router.post(
        "/auth/register",
        operation_id="register",
        openapi_extra=needs("public"),
        summary="Create an account",
        status_code=201,
        responses=problems(400, 422, 429),
    )
    async def register(data: RegisterRequest, client: FromClient) -> User:
        user = await identity.register(data.email, data.password, data.display_name.strip(), client)
        return User.model_validate(user, from_attributes=True)

    @router.post(
        "/auth/login",
        operation_id="login",
        openapi_extra=needs("public"),
        summary="Log in",
        responses=problems(400, 401, 422, 429),
    )
    async def login(data: LoginRequest, client: FromClient, response: Response) -> TokenResponse:
        return _answer(response, await identity.login(data.email, data.password, data.org_id, client))

    @router.post(
        "/auth/refresh",
        operation_id="refreshToken",
        openapi_extra=needs("public"),
        summary="Exchange the refresh cookie for a new access token",
        responses=problems(400, 401, 409, 422, 429),
    )
    async def refresh(
        client: FromClient,
        response: Response,
        data: RefreshRequest | None = None,
        token: Annotated[str | None, Cookie(alias=COOKIE, include_in_schema=False)] = None,
    ) -> TokenResponse:
        return _answer(response, await identity.refresh(token, data.org_id if data else None, client))

    @router.post(
        "/auth/logout",
        operation_id="logout",
        openapi_extra=needs("self"),
        summary="End the current session",
        status_code=204,
        responses=problems(401, 403, 409, 429),
    )
    async def logout(caller: Caller, client: FromClient, response: Response) -> None:
        await identity.end_session(caller, caller.session, client)
        response.delete_cookie(COOKIE, **COOKIE_OPTIONS)

    @router.get(
        "/me",
        operation_id="getMe",
        openapi_extra=needs("self"),
        summary="Current user with memberships and permissions",
        response_model_exclude_none=True,
        responses=problems(401, 403, 429),
    )
    async def me(caller: Caller) -> Me:
        found = await identity.profile(caller)
        return Me.model_validate(
            {
                "user": found.user,
                "org_id": caller.org_id,
                "organizations": found.organizations,
                "memberships": found.memberships,
                "permissions": found.permissions,
            },
            from_attributes=True,
        )

    @router.post(
        "/me/password",
        operation_id="changePassword",
        openapi_extra=needs("self"),
        summary="Change the own password and end all other sessions",
        status_code=204,
        responses=problems(400, 401, 403, 409, 422, 429),
    )
    async def password(data: PasswordChange, caller: Caller, client: FromClient) -> None:
        await identity.change_password(caller, data.current_password, data.new_password, client)

    @router.get(
        "/me/sessions",
        operation_id="listSessions",
        openapi_extra=needs("self"),
        summary="List own sessions",
        response_model_exclude_none=True,
        responses=problems(400, 401, 403, 429),
    )
    async def sessions(caller: Caller, page: Paging) -> SessionPage:
        rows, last = await identity.sessions(caller, page)
        items = [Session(**row._mapping, current=row.id == caller.session_id) for row in rows]
        return SessionPage(items=items, next_cursor=cursor_of(last) if last else None)

    @router.delete(
        "/me/sessions/{session_id}",
        operation_id="revokeSession",
        openapi_extra=needs("self"),
        summary="End one session",
        status_code=204,
        responses=problems(401, 403, 404, 409, 429),
    )
    async def revoke(session_id: UUID, caller: Caller, client: FromClient) -> None:
        await identity.end_session(caller, session_id, client)

    return router


def create_key_router(identity: Identity) -> APIRouter:
    router = APIRouter(tags=["Organizations"])

    @router.get(
        "/api-keys",
        operation_id="listApiKeys",
        openapi_extra=needs("apikey:manage"),
        summary="List API keys without secrets",
        response_model_exclude_none=True,
        responses=problems(400, 401, 403, 429),
    )
    async def keys(caller: Caller, page: Paging) -> ApiKeyPage:
        rows, last = await identity.keys(caller, page)
        items = [ApiKey.model_validate(row, from_attributes=True) for row in rows]
        return ApiKeyPage(items=items, next_cursor=cursor_of(last) if last else None)

    @router.post(
        "/api-keys",
        operation_id="createApiKey",
        openapi_extra=needs("apikey:manage"),
        summary="Create an API key; the secret is returned once",
        status_code=201,
        response_model_exclude_none=True,
        responses=problems(400, 401, 403, 409, 422, 429),
    )
    async def create(
        data: ApiKeyCreate, caller: Caller, client: FromClient, response: Response, repeat: RepeatKey = None
    ) -> ApiKeyCreated:
        response.headers["Cache-Control"] = "no-store"
        return await identity.create_key(caller, data, repeat, client)

    @router.delete(
        "/api-keys/{api_key_id}",
        operation_id="revokeApiKey",
        openapi_extra=needs("apikey:manage"),
        summary="Revoke an API key",
        status_code=204,
        responses=problems(401, 403, 404, 409, 429),
    )
    async def revoke(api_key_id: UUID, caller: Caller, client: FromClient) -> None:
        await identity.revoke_key(caller, api_key_id, client)

    return router
