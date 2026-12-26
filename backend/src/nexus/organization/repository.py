"""SQL of the organization module. Row-level security limits it to the organization a second time.

Only organizations and accepting an invitation use the system role: see the service.
"""

from collections.abc import Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Row, text

from nexus.organization.domain import INVITATION_LIFE
from nexus.platform.uow import Transaction, unique_name

_ORGANIZATIONS = text(
    "SELECT id, name, slug, status, fair_share_weight, created_at FROM nexus.organizations"
    " WHERE (CAST(:after AS uuid) IS NULL OR id > :after) ORDER BY id LIMIT :limit"
)
_ORGANIZATION = text(
    "SELECT id, name, slug, status, fair_share_weight, created_at FROM nexus.organizations WHERE id = :id"
)
_ADD_ORGANIZATION = text(
    "INSERT INTO nexus.organizations (name, slug, fair_share_weight) VALUES (:name, :slug, :weight)"
    " RETURNING id, name, slug, status, fair_share_weight, created_at"
)
_CHANGE_ORGANIZATION = text(
    "UPDATE nexus.organizations SET name = coalesce(:name, name), status = coalesce(:status, status),"
    " fair_share_weight = coalesce(:weight, fair_share_weight) WHERE id = :id AND status <> 'DELETED'"
    " RETURNING id, name, slug, status, fair_share_weight, created_at"
)
_TEAMS = text(
    "SELECT id, org_id, name, fair_share_weight, created_at FROM nexus.teams"
    " WHERE org_id = :org AND (CAST(:after AS uuid) IS NULL OR id > :after) ORDER BY id LIMIT :limit"
)
_TEAM_IDS = text("SELECT id FROM nexus.teams WHERE org_id = :org ORDER BY id")
_TEAM = text("SELECT id FROM nexus.teams WHERE org_id = :org AND id = :id")
_ADD_TEAM = text(
    "INSERT INTO nexus.teams (org_id, name, fair_share_weight) VALUES (:org, :name, :weight)"
    " RETURNING id, org_id, name, fair_share_weight, created_at"
)
_ADD_QUEUE = text("INSERT INTO nexus.queues (org_id, team_id, name) VALUES (:org, :team, :name)")
_CHANGE_TEAM = text(
    "UPDATE nexus.teams SET name = coalesce(:name, name),"
    " fair_share_weight = coalesce(:weight, fair_share_weight) WHERE org_id = :org AND id = :id"
    " RETURNING id, org_id, name, fair_share_weight, created_at"
)
_MEMBERS = text(
    "SELECT m.id, m.org_id, m.user_id, u.email, u.display_name, m.team_id, m.role_id AS role"
    " FROM nexus.memberships m JOIN nexus.users u ON u.id = m.user_id"
    " WHERE m.org_id = :org AND (CAST(:after AS uuid) IS NULL OR m.id > :after) ORDER BY m.id LIMIT :limit"
)
_MEMBER = text(
    "SELECT m.id, m.org_id, m.user_id, u.email, u.display_name, m.team_id, m.role_id AS role"
    " FROM nexus.memberships m JOIN nexus.users u ON u.id = m.user_id"
    " WHERE m.org_id = :org AND m.id = :id FOR UPDATE OF m"
)
# Ordered by ID, so that two administrators who remove each other wait and do not deadlock.
_ADMINISTRATORS = text(
    "SELECT id FROM nexus.memberships WHERE org_id = :org AND role_id = 'ORG_ADMIN' ORDER BY id FOR UPDATE"
)
_CHANGE_ROLE = text("UPDATE nexus.memberships SET role_id = :role WHERE org_id = :org AND id = :id")
_REMOVE_MEMBER = text("DELETE FROM nexus.memberships WHERE org_id = :org AND id = :id")
# When the last membership is gone. Otherwise the keys would work again after a new invitation.
_REVOKE_KEYS = text(
    "UPDATE nexus.api_keys SET revoked_at = now() WHERE org_id = :org AND user_id = :user"
    " AND revoked_at IS NULL"
    " AND NOT EXISTS (SELECT FROM nexus.memberships WHERE org_id = :org AND user_id = :user)"
)
_ADD_MEMBER = text(
    "INSERT INTO nexus.memberships (org_id, user_id, team_id, role_id) VALUES (:org, :user, :team, :role)"
    " ON CONFLICT (org_id, user_id, team_id) DO NOTHING RETURNING id"
)
_INVITATIONS = text(
    "SELECT id, email, role_id AS role, team_id, expires_at FROM nexus.invitations"
    " WHERE org_id = :org AND accepted_at IS NULL AND expires_at > now()"
    " AND (:everywhere OR team_id = ANY (CAST(:teams AS uuid[])))"
    " AND (CAST(:after AS uuid) IS NULL OR id > :after) ORDER BY id LIMIT :limit"
)
_ADD_INVITATION = text(
    "INSERT INTO nexus.invitations (org_id, team_id, email, role_id, token_hash, invited_by, expires_at)"
    " VALUES (:org, :team, :email, :role, :hash, :by, now() + :life)"
    " RETURNING id, email, role_id AS role, team_id, expires_at"
)
_INVITATION = text(
    "SELECT id, team_id FROM nexus.invitations"
    " WHERE org_id = :org AND id = :id AND accepted_at IS NULL AND expires_at > now() FOR UPDATE"
)
_WITHDRAW = text("UPDATE nexus.invitations SET expires_at = now() WHERE org_id = :org AND id = :id")
_WITHDRAW_BY = text(
    "UPDATE nexus.invitations SET expires_at = now()"
    " WHERE org_id = :org AND invited_by = :user AND accepted_at IS NULL AND expires_at > now()"
)
_BY_TOKEN = text(
    "SELECT i.id, i.org_id, i.team_id, i.role_id AS role FROM nexus.invitations i"
    " JOIN nexus.organizations o ON o.id = i.org_id AND o.status = 'ACTIVE'"
    " JOIN nexus.users u ON u.id = :user AND lower(u.email) = lower(i.email)"
    " WHERE i.token_hash = :hash AND i.accepted_at IS NULL AND i.expires_at > now() FOR UPDATE OF i"
)
_ACCEPTED = text("UPDATE nexus.invitations SET accepted_at = now() WHERE id = :id")
_AUDIT = text(
    "SELECT id, actor_type, actor_id, action, target_type, target_id, outcome, trace_id, created_at"
    " FROM nexus.audit_logs WHERE org_id = :org AND (CAST(:after AS uuid) IS NULL OR id < :after)"
    " AND created_at >= coalesce(CAST(:start AS timestamptz), '-infinity')"
    " AND created_at < coalesce(CAST(:end AS timestamptz), 'infinity') ORDER BY id DESC LIMIT :limit"
)

Found = Row[Any] | None
Rows = Sequence[Row[Any]]


async def organizations(tx: Transaction, limit: int, after: UUID | None) -> Rows:
    return (await tx.connection.execute(_ORGANIZATIONS, {"limit": limit, "after": after})).all()


async def organization(tx: Transaction, org: UUID) -> Found:
    return (await tx.connection.execute(_ORGANIZATION, {"id": org})).one_or_none()


async def add_organization(tx: Transaction, name: str, slug: str, weight: float) -> Row[Any]:
    with unique_name():
        row = {"name": name, "slug": slug, "weight": weight}
        return (await tx.connection.execute(_ADD_ORGANIZATION, row)).one()


async def change_organization(
    tx: Transaction, org: UUID, name: str | None, status: str | None, weight: float | None
) -> Found:
    with unique_name():
        row = {"id": org, "name": name, "status": status, "weight": weight}
        return (await tx.connection.execute(_CHANGE_ORGANIZATION, row)).one_or_none()


async def teams(tx: Transaction, org: UUID, limit: int, after: UUID | None) -> Rows:
    return (await tx.connection.execute(_TEAMS, {"org": org, "limit": limit, "after": after})).all()


async def team_exists(tx: Transaction, org: UUID | None, team: UUID) -> bool:
    return (await tx.connection.execute(_TEAM, {"org": org, "id": team})).scalar() is not None


async def add_team(tx: Transaction, org: UUID, name: str, weight: float) -> Row[Any]:
    """With a queue of the same name, because nobody could submit a job otherwise."""
    with unique_name():
        row = (await tx.connection.execute(_ADD_TEAM, {"org": org, "name": name, "weight": weight})).one()
        await tx.connection.execute(_ADD_QUEUE, {"org": org, "team": row.id, "name": name})
        return row


async def change_team(
    tx: Transaction, org: UUID | None, team: UUID, name: str | None, weight: float | None
) -> Row[Any]:
    with unique_name():
        row = {"org": org, "id": team, "name": name, "weight": weight}
        return (await tx.connection.execute(_CHANGE_TEAM, row)).one()


async def members(tx: Transaction, org: UUID, limit: int, after: UUID | None) -> Rows:
    return (await tx.connection.execute(_MEMBERS, {"org": org, "limit": limit, "after": after})).all()


async def lock_administrators(tx: Transaction, org: UUID | None) -> set[UUID]:
    return set((await tx.connection.execute(_ADMINISTRATORS, {"org": org})).scalars())


async def lock_member(tx: Transaction, org: UUID | None, member: UUID) -> Found:
    return (await tx.connection.execute(_MEMBER, {"org": org, "id": member})).one_or_none()


async def change_role(tx: Transaction, org: UUID | None, member: UUID, role: str) -> None:
    await tx.connection.execute(_CHANGE_ROLE, {"org": org, "id": member, "role": role})


async def remove_member(tx: Transaction, org: UUID | None, member: UUID) -> None:
    await tx.connection.execute(_REMOVE_MEMBER, {"org": org, "id": member})


async def revoke_keys(tx: Transaction, org: UUID | None, user: UUID) -> None:
    await tx.connection.execute(_REVOKE_KEYS, {"org": org, "user": user})


async def add_member(tx: Transaction, org: UUID, user: UUID, team: UUID | None, role: str) -> UUID | None:
    row = {"org": org, "user": user, "team": team, "role": role}
    member: UUID | None = (await tx.connection.execute(_ADD_MEMBER, row)).scalar()
    return member


async def invitations(
    tx: Transaction, org: UUID, everywhere: bool, teams: Sequence[UUID], limit: int, after: UUID | None
) -> Rows:
    row = {"org": org, "everywhere": everywhere, "teams": list(teams), "limit": limit, "after": after}
    return (await tx.connection.execute(_INVITATIONS, row)).all()


async def add_invitation(
    tx: Transaction, org: UUID, team: UUID | None, email: str, role: str, token_hash: bytes, by: UUID
) -> Row[Any]:
    row = {"org": org, "team": team, "email": email, "role": role, "hash": token_hash, "by": by}
    return (await tx.connection.execute(_ADD_INVITATION, row | {"life": INVITATION_LIFE})).one()


async def lock_invitation(tx: Transaction, org: UUID | None, invitation: UUID) -> Found:
    return (await tx.connection.execute(_INVITATION, {"org": org, "id": invitation})).one_or_none()


async def withdraw(tx: Transaction, org: UUID | None, invitation: UUID) -> None:
    await tx.connection.execute(_WITHDRAW, {"org": org, "id": invitation})


async def withdraw_all_by(tx: Transaction, org: UUID | None, user: UUID) -> None:
    await tx.connection.execute(_WITHDRAW_BY, {"org": org, "user": user})


async def lock_by_token(tx: Transaction, token_hash: bytes, user: UUID) -> Found:
    return (await tx.connection.execute(_BY_TOKEN, {"hash": token_hash, "user": user})).one_or_none()


async def accepted(tx: Transaction, invitation: UUID) -> None:
    await tx.connection.execute(_ACCEPTED, {"id": invitation})


async def audit_logs(
    tx: Transaction, org: UUID, start: datetime | None, end: datetime | None, limit: int, after: UUID | None
) -> Rows:
    row = {"org": org, "start": start, "end": end, "limit": limit, "after": after}
    return (await tx.connection.execute(_AUDIT, row)).all()


async def team_ids(tx: Transaction, org: UUID) -> Sequence[UUID]:
    return (await tx.connection.execute(_TEAM_IDS, {"org": org})).scalars().all()
