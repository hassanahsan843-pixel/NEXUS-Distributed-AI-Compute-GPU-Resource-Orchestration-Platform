"""Use cases of accounts and sessions. The only part of this module that others may import."""

import asyncio
import secrets
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import cached_property
from typing import Any, cast
from uuid import UUID

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy import Row

from nexus.identity import repository
from nexus.identity.domain import (
    ACCESS_SECONDS,
    ApiKey,
    InvalidCredentials,
    RefreshToken,
    lock_seconds,
    password_problem,
)
from nexus.identity.schemas import ApiKey as KnownKey
from nexus.identity.schemas import ApiKeyCreate, ApiKeyCreated
from nexus.identity.tokens import Claims, Tokens
from nexus.platform.errors import (
    NotAuthenticated,
    NotFound,
    NotPermitted,
    RequestInProgress,
    ValidationFailed,
)
from nexus.platform.http import Client, Page, Principal
from nexus.platform.idempotency import Reply, once
from nexus.platform.permissions import MATRIX, Assignment, Role
from nexus.platform.ratelimit import Limit, RateLimiter
from nexus.platform.uow import Actor, Transaction, UnitOfWork

ACCOUNT = Limit("login-account", 10, alone=3)
SYSTEM = Actor("SYSTEM", "identity")


class Passwords:
    """Argon2id. Each calculation takes 64 MiB, so only two run at once, outside the event loop."""

    def __init__(self) -> None:
        self._hasher, self._slots = PasswordHasher(), asyncio.Semaphore(2)

    @cached_property
    def _nobody(self) -> str:
        return self._hasher.hash(secrets.token_hex())

    def _verify(self, stored: str | None, password: str) -> bool:
        try:
            return self._hasher.verify(stored or self._nobody, password) and stored is not None
        except (VerificationError, InvalidHashError):
            return False

    async def hash(self, password: str) -> str:
        async with self._slots:
            return await asyncio.to_thread(self._hasher.hash, password)

    async def verify(self, stored: str | None, password: str) -> bool:
        """Takes the same time for an account that does not exist, so the time tells nothing."""
        async with self._slots:
            return await asyncio.to_thread(self._verify, stored, password)

    def outdated(self, stored: str) -> bool:
        return self._hasher.check_needs_rehash(stored)


@dataclass(frozen=True, slots=True)
class Grant:
    access_token: str
    refresh_token: RefreshToken
    session_seconds: int
    expires_in: int = ACCESS_SECONDS


@dataclass(frozen=True, slots=True)
class Profile:
    user: Row[Any]
    organizations: Sequence[Row[Any]]
    memberships: Sequence[Row[Any]]
    permissions: Sequence[str]


class Identity:
    def __init__(self, api: UnitOfWork, system: UnitOfWork, tokens: Tokens, limiter: RateLimiter) -> None:
        self._api, self._system, self._tokens, self._limiter = api, system, tokens, limiter
        self._passwords = Passwords()

    # ---- without a token
    async def register(self, email: str, password: str, name: str, client: Client) -> Row[Any]:
        if problem := password_problem(password, email):
            raise ValidationFailed("password", problem)
        hashed = await self._passwords.hash(password)
        async with self._system(replace(SYSTEM, source_ip=client.address)) as tx:
            user = await repository.add(tx, email, name, hashed)
            if user is None:
                raise ValidationFailed("email", "This address has an account already", "EMAIL_TAKEN")
            tx.actor = _as_user(tx, user.id)
            tx.audit("auth.register", "user", user.id)
        return user

    async def login(self, email: str, password: str, org_id: UUID | None, client: Client) -> Grant:
        await self._limiter.check(ACCOUNT, email)
        async with self._system(SYSTEM) as tx:
            user = await repository.by_email(tx, email)
        # No transaction is open during the slow part.
        correct = await self._passwords.verify(user.password_hash if user else None, password)
        if user is None:
            raise InvalidCredentials
        fresh = None
        if correct and self._passwords.outdated(user.password_hash):
            fresh = await self._passwords.hash(password)
        actor = Actor("USER", str(user.id), user_id=user.id, source_ip=client.address)
        async with self._system(actor) as tx:
            now = await repository.lock(tx, user.id)
            refused = (
                "locked"
                if now.locked
                else "disabled"
                if now.status == "DISABLED"
                else "wrong password"
                if not correct or now.password_hash != user.password_hash
                else None
            )
            if refused is None:
                await repository.login_succeeded(tx, user.id, fresh)
                org = await _choose(tx, user.id, org_id, None)
                token = RefreshToken.new()
                session = await repository.open_session(tx, user.id, org, token, client.user_agent)
                tx.audit("auth.login", "session", session.id)
                return self._grant(user.id, session, org, token)
            if refused == "wrong password":
                failures = now.failed_logins + 1
                await repository.login_failed(tx, user.id, failures, lock_seconds(failures))
            tx.audit("auth.login", "user", user.id, outcome="DENIED", detail={"reason": refused})
        raise InvalidCredentials  # after the commit, which keeps the count

    async def refresh(self, value: str | None, org_id: UUID | None, client: Client) -> Grant:
        token = RefreshToken.parse(value or "")
        if token is None:
            raise NotAuthenticated
        async with self._system(replace(SYSTEM, source_ip=client.address)) as tx:
            session = await repository.by_family(tx, token)
            if session is not None and session.active and session.status != "DISABLED":
                tx.actor = _as_user(tx, session.user_id)
                if secrets.compare_digest(session.refresh_hash, token.hash):
                    org = await _choose(tx, session.user_id, org_id, session.org_id)
                    renewed = RefreshToken.new(token.family)
                    row = await repository.rotate(tx, session.id, org, renewed)
                    return self._grant(session.user_id, row, org, renewed)
                if session.just_refreshed:  # refused, too, but the session goes on
                    raise RequestInProgress
                await repository.revoke(tx, session.user_id, session.id)
                tx.audit("auth.refresh_reused", "session", session.id, outcome="DENIED")
        raise NotAuthenticated("The session has ended")  # after the commit, which keeps the revocation

    def _grant(self, user: UUID, session: Row[Any], org: UUID | None, token: RefreshToken) -> Grant:
        return Grant(self._tokens.issue(Claims(user, session.id, org)), token, session.seconds)

    # ---- with a token
    async def authenticate(self, token: str) -> Principal:
        return await self._present(self._tokens.read(token))

    async def again(self, caller: Principal) -> Principal:
        """The same person now, for a connection that stays open. Refused if the session or role has ended."""
        chosen = caller.org_id if caller.is_super_admin and not caller.assignments else None
        claims = Claims(caller.user_id, caller.session, None if chosen else caller.org_id)
        found = await self._present(claims)
        if chosen is None:
            return found
        if not found.is_super_admin:
            raise NotAuthenticated("Only a Super Admin may choose an organization")
        return replace(found, org_id=chosen, assignments=())

    async def _present(self, claims: Claims) -> Principal:
        actor = Actor("USER", str(claims.user_id), claims.org_id, claims.user_id)
        async with self._api(actor) as tx:
            found = await repository.caller(tx, claims.user_id, claims.session_id, claims.org_id)
        if found is None or found.status == "DISABLED":
            raise NotAuthenticated("The session has ended")
        if claims.org_id and not found.roles:
            raise NotAuthenticated("You are no longer a member of this organization")
        return Principal(
            claims.user_id,
            claims.session_id,
            claims.org_id,
            found.is_super_admin,
            found.status == "PENDING",
            _assignments(found.roles),
        )

    async def authenticate_key(self, value: str) -> Principal:
        """The organization is known only after the key was found, so this runs with the system role."""
        key = ApiKey.parse(value)
        if key is None:
            raise NotAuthenticated("The API key is not valid")
        async with self._system(SYSTEM) as tx:
            found = await repository.by_key(tx, key)
            if (
                found is None
                or not secrets.compare_digest(found.secret_hash, key.hash)
                or found.status == "DISABLED"
                or not (found.roles or found.is_super_admin)
            ):
                raise NotAuthenticated("The API key is not valid")
            await repository.key_used(tx, found.id)
        return Principal(
            found.user_id,
            None,
            found.org_id,
            found.is_super_admin,
            found.status == "PENDING",
            _assignments(found.roles),
            found.id,
            frozenset(found.scopes),
        )

    async def enter(self, caller: Principal, org: UUID, client: Client, request: str) -> Principal:
        """A Super Admin works in any organization. Each request is audited there."""
        if caller.key_id:
            raise NotPermitted("An API key works only in its own organization")
        if not caller.is_super_admin:
            raise NotPermitted("Only a Super Admin may choose an organization with X-Org-Id")
        inside = replace(caller, org_id=org, assignments=())
        async with self._system(inside.actor(client)) as tx:
            if not await repository.organization_exists(tx, org):
                raise NotFound
            tx.audit("org.access", "organization", org, detail={"request": request})
        return inside

    async def refused(self, caller: Principal, client: Client, request: str, permission: str) -> None:
        async with self._system(caller.actor(client)) as tx:
            tx.audit("access.denied", detail={"request": request, "permission": permission}, outcome="DENIED")

    async def profile(self, caller: Principal) -> Profile:
        async with self._system(caller.actor()) as tx:
            return Profile(
                await repository.by_id(tx, caller.user_id),
                await repository.organizations(tx, caller.user_id),
                await repository.memberships(tx, caller.user_id, caller.org_id),
                sorted(p for p in MATRIX if caller.scope(p)),
            )

    async def sessions(self, caller: Principal, page: Page) -> tuple[Sequence[Row[Any]], UUID | None]:
        async with self._system(caller.actor()) as tx:
            rows = await repository.sessions(tx, caller.user_id, page.limit + 1, page.after)
        return rows[: page.limit], rows[page.limit - 1].id if len(rows) > page.limit else None

    async def end_session(self, caller: Principal, session: UUID, client: Client) -> None:
        async with self._system(caller.actor(client)) as tx:
            if not await repository.revoke(tx, caller.user_id, session):
                raise NotFound
            tx.audit("auth.logout", "session", session)

    async def change_password(self, caller: Principal, current: str, new: str, client: Client) -> None:
        async with self._system(caller.actor()) as tx:
            user = await repository.by_id(tx, caller.user_id)
        await self._limiter.check(ACCOUNT, user.email.lower())
        if not await self._passwords.verify(user.password_hash, current):
            async with self._system(caller.actor(client)) as tx:
                tx.audit("auth.password", "user", user.id, outcome="DENIED")
            raise ValidationFailed("current_password", "This is not your current password")
        problem = "Choose a different password" if new == current else password_problem(new, user.email)
        if problem:
            raise ValidationFailed("new_password", problem)
        hashed = await self._passwords.hash(new)
        async with self._system(caller.actor(client)) as tx:
            if (await repository.lock(tx, user.id)).password_hash != user.password_hash:
                raise ValidationFailed("current_password", "The password was changed at the same time")
            await repository.set_password(tx, user.id, hashed, "ACTIVE")
            await repository.revoke_all(tx, user.id, keep=caller.session)
            tx.audit("auth.password", "user", user.id)

    # ---- API keys
    async def create_key(
        self, caller: Principal, data: ApiKeyCreate, repeat: str | None, client: Client
    ) -> ApiKeyCreated:
        """The secret is in the first answer only. It is not stored, so a repetition returns the rest."""
        key = ApiKey.new()

        async with self._api(caller.actor(client)) as tx:

            async def work() -> Reply:
                scopes = _key_scopes(caller, data)
                org, user = caller.organization, caller.user_id
                made = await repository.add_key(tx, org, user, data.name, key, scopes, data.expires_at)
                tx.audit("apikey.create", "api_key", made.id, detail={"scopes": scopes})
                return Reply(201, KnownKey.model_validate(made, from_attributes=True).model_dump(mode="json"))

            if repeat is None:
                reply = await work()
            else:
                request = data.model_dump(mode="json")
                reply = await once(tx, key=repeat, endpoint="POST /api-keys", request=request, work=work)
        return ApiKeyCreated(key=KnownKey(**reply.body), secret=None if reply.replayed else str(key))

    async def keys(self, caller: Principal, page: Page) -> tuple[Sequence[Row[Any]], UUID | None]:
        org, everyone = caller.organization, caller.scope("apikey:manage").everywhere
        async with self._api(caller.actor()) as tx:
            rows = await repository.keys(tx, org, caller.user_id, everyone, page.limit + 1, page.after)
        return rows[: page.limit], rows[page.limit - 1].id if len(rows) > page.limit else None

    async def revoke_key(self, caller: Principal, key: UUID, client: Client) -> None:
        org, everyone = caller.organization, caller.scope("apikey:manage").everywhere
        async with self._api(caller.actor(client)) as tx:
            if not await repository.revoke_key(tx, org, caller.user_id, everyone, key):
                raise NotFound  # also for the key of somebody else, which the caller cannot list
            tx.audit("apikey.revoke", "api_key", key)


def _assignments(roles: Sequence[str]) -> tuple[Assignment, ...]:
    parts = (entry.split(":") for entry in roles)
    return tuple(Assignment(cast(Role, role), UUID(team) if team else None) for role, team in parts)


def _key_scopes(caller: Principal, data: ApiKeyCreate) -> list[str]:
    for scope in data.scopes:
        if scope == "apikey:manage":  # else a stolen key could make another one that outlives it
            raise ValidationFailed("scopes", "An API key cannot manage API keys")
        if not caller.scope(scope):
            raise ValidationFailed("scopes", f"You do not have the permission {scope}")
    if data.expires_at and data.expires_at <= datetime.now(UTC):
        raise ValidationFailed("expires_at", "This is in the past")
    return sorted(set(data.scopes))


async def temporary_password(system: UnitOfWork, email: str, *, reset: bool = False) -> str | None:
    """For the command line. Creates a Super Admin if nobody has this address.

    Returns None if the account has a password already. A new one must be changed at the first login.
    """
    password = secrets.token_urlsafe(15)
    hashed = await Passwords().hash(password)
    async with system(Actor("SYSTEM", "command line")) as tx:
        user = await repository.by_email(tx, email)
        if user is None:
            user = await repository.add(tx, email, "Administrator", hashed, status="PENDING", admin=True)
            if user is None:
                raise RuntimeError("this account was created at the same time")
        elif (await repository.lock(tx, user.id)).password_hash is not None and not reset:
            return None
        else:
            await repository.set_password(tx, user.id, hashed, "PENDING")
            await repository.revoke_all(tx, user.id)
        tx.audit("auth.temporary_password", "user", user.id)
    return password


def _as_user(tx: Transaction, user: UUID) -> Actor:
    return replace(tx.actor, type="USER", id=str(user), user_id=user)


async def _choose(tx: Transaction, user: UUID, wanted: UUID | None, last: UUID | None) -> UUID | None:
    """The wanted organization, else that of the session, else the first. Audit entries belong to it."""
    own = [row.id for row in await repository.organizations(tx, user)]
    if wanted and wanted not in own:
        raise ValidationFailed("org_id", "You are not a member of this organization")
    org = wanted or (last if last in own else next(iter(own), None))
    tx.actor = replace(tx.actor, org_id=org)
    return org
