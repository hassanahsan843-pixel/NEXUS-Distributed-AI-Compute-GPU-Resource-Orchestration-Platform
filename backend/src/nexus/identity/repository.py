"""SQL of the identity module.

Except for `caller` and the management of API keys it runs with the system role, which sees all tenants. So
every query names its user.
"""

from collections.abc import Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Row, text

from nexus.identity.domain import REFRESH_REPEAT, SESSION_IDLE, SESSION_LONGEST, ApiKey, RefreshToken
from nexus.platform.uow import Transaction

_BY_EMAIL = text(
    "SELECT id, email, display_name, status, is_super_admin, created_at, password_hash"
    " FROM nexus.users WHERE lower(email) = :email"
)
_BY_ID = text(
    "SELECT id, email, display_name, status, is_super_admin, created_at, password_hash"
    " FROM nexus.users WHERE id = :id"
)
_LOCK = text(
    "SELECT status, password_hash, failed_logins, coalesce(locked_until > now(), false) AS locked"
    " FROM nexus.users WHERE id = :id FOR UPDATE"
)
_ADD = text(
    "INSERT INTO nexus.users (email, display_name, password_hash, status, is_super_admin)"
    " VALUES (:email, :name, :hash, :status, :admin)"
    " ON CONFLICT (lower(email)) DO NOTHING"
    " RETURNING id, email, display_name, status, is_super_admin, created_at"
)
_FAILED = text(
    "UPDATE nexus.users SET failed_logins = :count,"
    " locked_until = now() + make_interval(secs => :seconds) WHERE id = :id"
)
_SUCCEEDED = text(
    "UPDATE nexus.users SET failed_logins = 0, locked_until = NULL,"
    " password_hash = coalesce(:hash, password_hash) WHERE id = :id"
)
_PASSWORD = text(
    "UPDATE nexus.users SET password_hash = :hash, status = :status, failed_logins = 0, locked_until = NULL"
    " WHERE id = :id"
)
_ORGANIZATIONS = text(
    "SELECT o.id, o.name, o.slug FROM nexus.organizations o CROSS JOIN LATERAL (SELECT id"
    " FROM nexus.memberships WHERE org_id = o.id AND user_id = :user ORDER BY id LIMIT 1) oldest"
    " WHERE o.status = 'ACTIVE' ORDER BY oldest.id"
)
_MEMBERSHIPS = text(
    "SELECT m.id, m.org_id, m.user_id, u.email, u.display_name, m.team_id, m.role_id AS role"
    " FROM nexus.memberships m JOIN nexus.users u ON u.id = m.user_id"
    " WHERE m.user_id = :user AND m.org_id = :org ORDER BY m.id"
)
_OPEN = text(
    "INSERT INTO nexus.sessions (user_id, org_id, family_hash, refresh_hash, user_agent, expires_at)"
    " VALUES (:user, :org, :family, :hash, :agent, now() + :idle)"
    " RETURNING id, CAST(extract(epoch FROM expires_at - now()) AS int) AS seconds"
)
_BY_FAMILY = text(
    "SELECT s.id, s.user_id, s.org_id, s.refresh_hash, u.status,"
    " s.revoked_at IS NULL AND s.expires_at > now() AS active,"
    " coalesce(s.refreshed_at > now() - CAST(:repeat AS interval), false) AS just_refreshed"
    " FROM nexus.sessions s JOIN nexus.users u ON u.id = s.user_id"
    " WHERE s.family_hash = :family FOR UPDATE OF s"
)
_ROTATE = text(
    "UPDATE nexus.sessions SET refresh_hash = :hash, org_id = :org, refreshed_at = now(),"
    " expires_at = least(now() + :idle, created_at + :longest) WHERE id = :id"
    " RETURNING id, CAST(extract(epoch FROM expires_at - now()) AS int) AS seconds"
)
_SESSIONS = text(
    "SELECT id, user_agent, created_at, expires_at FROM nexus.sessions"
    " WHERE user_id = :user AND revoked_at IS NULL AND expires_at > now()"
    " AND (CAST(:after AS uuid) IS NULL OR id < :after)"
    " ORDER BY id DESC LIMIT :limit"
)
_REVOKE = text(
    "UPDATE nexus.sessions SET revoked_at = now()"
    " WHERE id = :id AND user_id = :user AND revoked_at IS NULL AND expires_at > now()"
    " RETURNING id"
)
_REVOKE_ALL = text(
    "UPDATE nexus.sessions SET revoked_at = now() WHERE user_id = :user AND revoked_at IS NULL"
    " AND id IS DISTINCT FROM CAST(:keep AS uuid)"
)
_CALLER = text(
    "SELECT u.status, u.is_super_admin, ARRAY(SELECT m.role_id || ':' || coalesce(m.team_id::text, '')"
    " FROM nexus.memberships m JOIN nexus.organizations o ON o.id = m.org_id AND o.status = 'ACTIVE'"
    " WHERE m.user_id = u.id AND m.org_id = CAST(:org AS uuid)) AS roles"
    " FROM nexus.sessions s JOIN nexus.users u ON u.id = s.user_id"
    " WHERE s.id = :id AND s.user_id = :user AND s.revoked_at IS NULL AND s.expires_at > now()"
)
_ORGANIZATION = text("SELECT id FROM nexus.organizations WHERE id = :id AND status <> 'DELETED'")

_BY_KEY = text(
    "SELECT k.id, k.user_id, k.org_id, k.scopes, k.secret_hash, u.status, u.is_super_admin,"
    " ARRAY(SELECT m.role_id || ':' || coalesce(m.team_id::text, '')"
    " FROM nexus.memberships m JOIN nexus.organizations o ON o.id = m.org_id AND o.status = 'ACTIVE'"
    " WHERE m.user_id = k.user_id AND m.org_id = k.org_id) AS roles"
    " FROM nexus.api_keys k JOIN nexus.users u ON u.id = k.user_id"
    " WHERE k.prefix = :prefix AND k.revoked_at IS NULL AND (k.expires_at IS NULL OR k.expires_at > now())"
)
# Once a minute is exact enough, and a busy key does not write at every request.
_KEY_USED = text(
    "UPDATE nexus.api_keys SET last_used_at = now()"
    " WHERE id = :id AND (last_used_at IS NULL OR last_used_at < now() - interval '1 minute')"
)
_ADD_KEY = text(
    "INSERT INTO nexus.api_keys (org_id, user_id, name, prefix, secret_hash, scopes, expires_at)"
    " VALUES (:org, :user, :name, :prefix, :hash, :scopes, :expires)"
    " RETURNING id, user_id, name, prefix, scopes, expires_at, last_used_at, created_at"
)
_KEYS = text(
    "SELECT id, user_id, name, prefix, scopes, expires_at, last_used_at, created_at FROM nexus.api_keys"
    " WHERE org_id = :org AND (:everyone OR user_id = :user) AND revoked_at IS NULL"
    " AND (CAST(:after AS uuid) IS NULL OR id > :after) ORDER BY id LIMIT :limit"
)
_REVOKE_KEY = text(
    "UPDATE nexus.api_keys SET revoked_at = now()"
    " WHERE org_id = :org AND id = :id AND (:everyone OR user_id = :user) AND revoked_at IS NULL"
    " RETURNING id"
)

UserRow = Row[Any]


async def by_email(tx: Transaction, email: str) -> UserRow | None:
    return (await tx.connection.execute(_BY_EMAIL, {"email": email.lower()})).one_or_none()


async def by_id(tx: Transaction, user: UUID) -> UserRow:
    return (await tx.connection.execute(_BY_ID, {"id": user})).one()


async def lock(tx: Transaction, user: UUID) -> Row[Any]:
    return (await tx.connection.execute(_LOCK, {"id": user})).one()


async def add(
    tx: Transaction, email: str, name: str, password_hash: str, *, status: str = "ACTIVE", admin: bool = False
) -> UserRow | None:
    row = {"email": email, "name": name, "hash": password_hash, "status": status, "admin": admin}
    return (await tx.connection.execute(_ADD, row)).one_or_none()


async def login_failed(tx: Transaction, user: UUID, count: int, seconds: int) -> None:
    await tx.connection.execute(_FAILED, {"id": user, "count": count, "seconds": seconds})


async def login_succeeded(tx: Transaction, user: UUID, new_hash: str | None) -> None:
    await tx.connection.execute(_SUCCEEDED, {"id": user, "hash": new_hash})


async def set_password(tx: Transaction, user: UUID, password_hash: str, status: str) -> None:
    await tx.connection.execute(_PASSWORD, {"id": user, "hash": password_hash, "status": status})


async def organizations(tx: Transaction, user: UUID) -> Sequence[Row[Any]]:
    return (await tx.connection.execute(_ORGANIZATIONS, {"user": user})).all()


async def memberships(tx: Transaction, user: UUID, org: UUID | None) -> Sequence[Row[Any]]:
    return (await tx.connection.execute(_MEMBERSHIPS, {"user": user, "org": org})).all()


async def open_session(
    tx: Transaction, user: UUID, org: UUID | None, token: RefreshToken, agent: str | None
) -> Row[Any]:
    row = {"user": user, "org": org, "agent": agent, "idle": SESSION_IDLE}
    return (await tx.connection.execute(_OPEN, row | {"family": token.family_hash, "hash": token.hash})).one()


async def by_family(tx: Transaction, token: RefreshToken) -> Row[Any] | None:
    row = {"family": token.family_hash, "repeat": REFRESH_REPEAT}
    return (await tx.connection.execute(_BY_FAMILY, row)).one_or_none()


async def rotate(tx: Transaction, session: UUID, org: UUID | None, token: RefreshToken) -> Row[Any]:
    row = {"id": session, "org": org, "hash": token.hash, "idle": SESSION_IDLE, "longest": SESSION_LONGEST}
    return (await tx.connection.execute(_ROTATE, row)).one()


async def sessions(tx: Transaction, user: UUID, limit: int, after: UUID | None) -> Sequence[Row[Any]]:
    return (await tx.connection.execute(_SESSIONS, {"user": user, "limit": limit, "after": after})).all()


async def revoke(tx: Transaction, user: UUID, session: UUID) -> bool:
    return (await tx.connection.execute(_REVOKE, {"id": session, "user": user})).scalar() is not None


async def revoke_all(tx: Transaction, user: UUID, keep: UUID | None = None) -> None:
    await tx.connection.execute(_REVOKE_ALL, {"user": user, "keep": keep})


async def caller(tx: Transaction, user: UUID, session: UUID, org: UUID | None) -> Row[Any] | None:
    """Runs with the role of the API at every request, so an ended session is refused at once."""
    return (await tx.connection.execute(_CALLER, {"id": session, "user": user, "org": org})).one_or_none()


async def organization_exists(tx: Transaction, org: UUID) -> bool:
    return (await tx.connection.execute(_ORGANIZATION, {"id": org})).scalar() is not None


async def by_key(tx: Transaction, key: ApiKey) -> Row[Any] | None:
    return (await tx.connection.execute(_BY_KEY, {"prefix": key.prefix})).one_or_none()


async def key_used(tx: Transaction, key: UUID) -> None:
    await tx.connection.execute(_KEY_USED, {"id": key})


async def add_key(
    tx: Transaction,
    org: UUID,
    user: UUID,
    name: str,
    key: ApiKey,
    scopes: Sequence[str],
    expires: datetime | None,
) -> Row[Any]:
    row = {"org": org, "user": user, "name": name, "prefix": key.prefix, "hash": key.hash}
    return (await tx.connection.execute(_ADD_KEY, row | {"scopes": list(scopes), "expires": expires})).one()


async def keys(
    tx: Transaction, org: UUID, user: UUID, everyone: bool, limit: int, after: UUID | None
) -> Sequence[Row[Any]]:
    row = {"org": org, "user": user, "everyone": everyone, "limit": limit, "after": after}
    return (await tx.connection.execute(_KEYS, row)).all()


async def revoke_key(tx: Transaction, org: UUID, user: UUID, everyone: bool, key: UUID) -> bool:
    row = {"org": org, "user": user, "everyone": everyone, "id": key}
    return (await tx.connection.execute(_REVOKE_KEY, row)).scalar() is not None
