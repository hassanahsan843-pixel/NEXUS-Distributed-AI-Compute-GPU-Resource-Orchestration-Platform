"""SQL of the identity module.

Except for `caller` it runs with the system role, which sees all tenants. So every query names its user.
"""

from collections.abc import Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import Row, text

from nexus.identity.domain import SESSION_IDLE, SESSION_LONGEST, RefreshToken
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
    "SELECT m.id, m.user_id, u.email, u.display_name, m.team_id, m.role_id AS role FROM nexus.memberships m"
    " JOIN nexus.users u ON u.id = m.user_id WHERE m.user_id = :user AND m.org_id = :org ORDER BY m.id"
)
_PERMISSIONS = text(
    "SELECT DISTINCT permission FROM nexus.role_permissions WHERE (role_id = 'SUPER_ADMIN' AND :admin)"
    " OR role_id IN (SELECT role_id FROM nexus.memberships WHERE user_id = :user AND org_id = :org)"
    " ORDER BY permission"
)
_OPEN = text(
    "INSERT INTO nexus.sessions (user_id, org_id, family_hash, refresh_hash, user_agent, expires_at)"
    " VALUES (:user, :org, :family, :hash, :agent, now() + :idle)"
    " RETURNING id, CAST(extract(epoch FROM expires_at - now()) AS int) AS seconds"
)
_BY_FAMILY = text(
    "SELECT s.id, s.user_id, s.org_id, s.refresh_hash, u.status,"
    " s.revoked_at IS NULL AND s.expires_at > now() AS active"
    " FROM nexus.sessions s JOIN nexus.users u ON u.id = s.user_id"
    " WHERE s.family_hash = :family FOR UPDATE OF s"
)
_ROTATE = text(
    "UPDATE nexus.sessions SET refresh_hash = :hash, org_id = :org,"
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
    "SELECT u.status, u.is_super_admin, EXISTS (SELECT FROM nexus.memberships m"
    " JOIN nexus.organizations o ON o.id = m.org_id AND o.status = 'ACTIVE'"
    " WHERE m.user_id = u.id AND m.org_id = CAST(:org AS uuid)) AS member"
    " FROM nexus.sessions s JOIN nexus.users u ON u.id = s.user_id"
    " WHERE s.id = :id AND s.user_id = :user AND s.revoked_at IS NULL AND s.expires_at > now()"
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


async def permissions(tx: Transaction, user: UUID, org: UUID | None, admin: bool) -> Sequence[str]:
    return (
        (await tx.connection.execute(_PERMISSIONS, {"user": user, "org": org, "admin": admin}))
        .scalars()
        .all()
    )


async def open_session(
    tx: Transaction, user: UUID, org: UUID | None, token: RefreshToken, agent: str | None
) -> Row[Any]:
    row = {"user": user, "org": org, "agent": agent, "idle": SESSION_IDLE}
    return (await tx.connection.execute(_OPEN, row | {"family": token.family_hash, "hash": token.hash})).one()


async def by_family(tx: Transaction, token: RefreshToken) -> Row[Any] | None:
    return (await tx.connection.execute(_BY_FAMILY, {"family": token.family_hash})).one_or_none()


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
