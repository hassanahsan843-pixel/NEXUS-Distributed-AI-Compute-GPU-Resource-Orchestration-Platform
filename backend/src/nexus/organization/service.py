"""Use cases of organizations and their members. The only part of this module that others may import."""

from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Row

from nexus.organization import repository
from nexus.organization.domain import check_role, hash_token, new_token
from nexus.organization.schemas import (
    Invitation,
    InvitationCreate,
    InvitationCreated,
    OrganizationCreate,
    OrganizationUpdate,
    Team,
    TeamCreate,
    TeamUpdate,
)
from nexus.platform.errors import InvalidState, NotFound, NotPermitted, ValidationFailed
from nexus.platform.http import Client, Page, Principal
from nexus.platform.idempotency import Reply, once
from nexus.platform.permissions import Role
from nexus.platform.uow import Transaction, UnitOfWork

Rows = Sequence[Row[Any]]
Slice = tuple[Rows, UUID | None]  # the rows of a page, and the last one if more follow


def _cut(rows: Rows, page: Page) -> Slice:
    return rows[: page.limit], rows[page.limit - 1].id if len(rows) > page.limit else None


async def teams_of(tx: Transaction, org: UUID) -> Sequence[UUID]:
    return await repository.team_ids(tx, org)


class Organizations:
    """`api` sees only the organization of the caller. `system` sees all: it is used only where that cannot
    work, each time with a check of its own."""

    def __init__(self, api: UnitOfWork, system: UnitOfWork) -> None:
        self._api, self._system = api, system

    # ---- organizations
    async def list(self, caller: Principal, page: Page) -> Slice:
        uow = self._system if caller.sees_all else self._api
        async with uow(caller.actor()) as tx:
            return _cut(await repository.organizations(tx, page.limit + 1, page.after), page)

    async def get(self, caller: Principal, org: UUID, client: Client) -> Row[Any]:
        async with self._system(self._inside(caller, org).actor(client)) as tx:
            found = await repository.organization(tx, org)
            if found is None:
                raise NotFound
            if org != caller.org_id:
                tx.audit("org.access", "organization", org)
            return found

    async def create(self, caller: Principal, data: OrganizationCreate, client: Client) -> Row[Any]:
        async with self._system(caller.actor(client)) as tx:
            made = await repository.add_organization(tx, data.name, data.slug, data.fair_share_weight)
            tx.actor = replace(tx.actor, org_id=made.id)
            tx.audit("org.create", "organization", made.id, detail={"slug": made.slug})
            return made

    async def update(
        self, caller: Principal, org: UUID, data: OrganizationUpdate, client: Client
    ) -> Row[Any]:
        inside = self._inside(caller, org)
        if not caller.is_super_admin and (data.status or data.fair_share_weight):
            raise NotPermitted("Only a Super Admin changes the status and the share of an organization")
        async with self._system(inside.actor(client)) as tx:
            changed = await repository.change_organization(
                tx, org, data.name, data.status, data.fair_share_weight
            )
            if changed is None:
                raise NotFound
            tx.audit("org.update", "organization", org, detail=data.model_dump(exclude_none=True))
            return changed

    @staticmethod
    def _inside(caller: Principal, org: UUID) -> Principal:
        if org != caller.org_id and not caller.sees_all:
            raise NotFound  # the same answer as for one that does not exist
        return replace(caller, org_id=org)

    # ---- teams
    async def teams(self, caller: Principal, page: Page) -> Slice:
        async with self._api(caller.actor()) as tx:
            rows = await repository.teams(tx, caller.organization, page.limit + 1, page.after)
            return _cut(rows, page)

    async def create_team(
        self, caller: Principal, data: TeamCreate, key: str | None, client: Client
    ) -> Reply:
        async with self._api(caller.actor(client)) as tx:

            async def work() -> Reply:
                made = await repository.add_team(tx, caller.organization, data.name, data.fair_share_weight)
                tx.audit("team.create", "team", made.id, detail={"name": made.name})
                team = Team.model_validate(made, from_attributes=True)
                return Reply(201, team.model_dump(mode="json"))

            if key is None:
                return await work()
            return await once(tx, key=key, endpoint="POST /teams", request=data.model_dump(), work=work)

    async def update_team(self, caller: Principal, team: UUID, data: TeamUpdate, client: Client) -> Row[Any]:
        async with self._api(caller.actor(client)) as tx:
            if not await repository.team_exists(tx, caller.org_id, team):
                raise NotFound
            caller.require("team:update", team)
            if data.fair_share_weight and not caller.scope("team:update").everywhere:
                raise NotPermitted("Only an Organization Admin changes the share of a team")
            changed = await repository.change_team(tx, caller.org_id, team, data.name, data.fair_share_weight)
            tx.audit("team.update", "team", team, detail=data.model_dump(exclude_none=True))
            return changed

    # ---- members
    async def members(self, caller: Principal, page: Page) -> Slice:
        async with self._api(caller.actor()) as tx:
            return _cut(await repository.members(tx, caller.organization, page.limit + 1, page.after), page)

    async def change_role(
        self, caller: Principal, member: UUID, role: Role, client: Client
    ) -> dict[str, Any]:
        async with self._api(caller.actor(client)) as tx:
            before = await self._managed(tx, caller, member, stays_admin=role == "ORG_ADMIN")
            if before.user_id == caller.user_id:
                raise NotPermitted("Nobody changes the own role")
            check_role(role, before.team_id)
            if role != before.role:
                await repository.change_role(tx, caller.org_id, member, role)
                await repository.withdraw_all_by(tx, caller.org_id, before.user_id)
                detail = {"user": str(before.user_id), "from": before.role, "to": role}
                tx.audit("member.update", "membership", member, detail=detail)
            return {**before._mapping, "role": role}

    async def remove_member(self, caller: Principal, member: UUID, client: Client) -> None:
        async with self._api(caller.actor(client)) as tx:
            before = await self._managed(tx, caller, member, stays_admin=False)
            await repository.remove_member(tx, caller.org_id, member)
            # Otherwise somebody could prepare a way back.
            await repository.withdraw_all_by(tx, caller.org_id, before.user_id)
            await repository.revoke_keys(tx, caller.org_id, before.user_id)
            detail = {"user": str(before.user_id), "role": before.role}
            tx.audit("member.remove", "membership", member, detail=detail)

    @staticmethod
    async def _managed(tx: Transaction, caller: Principal, member: UUID, *, stays_admin: bool) -> Row[Any]:
        """The membership, locked, if the caller manages it and the organization keeps an administrator."""
        administrators = await repository.lock_administrators(tx, caller.org_id)
        found = await repository.lock_member(tx, caller.org_id, member)
        if found is None:
            raise NotFound
        caller.require("member:manage", found.team_id)
        if administrators == {member} and not stays_admin:
            raise InvalidState("An organization needs at least one Organization Admin")
        return found

    # ---- invitations
    async def invitations(self, caller: Principal, page: Page) -> Slice:
        scope = caller.scope("member:manage")
        async with self._api(caller.actor()) as tx:
            rows = await repository.invitations(
                tx, caller.organization, scope.everywhere, sorted(scope.teams), page.limit + 1, page.after
            )
            return _cut(rows, page)

    async def invite(
        self, caller: Principal, data: InvitationCreate, key: str | None, client: Client
    ) -> InvitationCreated:
        """The token is in the first answer only. It is not stored, so a repetition returns the rest."""
        token = new_token()
        async with self._api(caller.actor(client)) as tx:

            async def work() -> Reply:
                if data.team_id and not await repository.team_exists(tx, caller.organization, data.team_id):
                    raise ValidationFailed("team_id", "There is no such team")
                caller.require("member:manage", data.team_id)
                check_role(data.role, data.team_id)
                made = await repository.add_invitation(
                    tx,
                    caller.organization,
                    data.team_id,
                    data.email,
                    data.role,
                    hash_token(token),
                    caller.user_id,
                )
                tx.audit("member.invite", "invitation", made.id, detail=data.model_dump(mode="json"))
                return Reply(
                    201, Invitation.model_validate(made, from_attributes=True).model_dump(mode="json")
                )

            if key is None:
                reply = await work()
            else:
                request = data.model_dump(mode="json")
                reply = await once(tx, key=key, endpoint="POST /invitations", request=request, work=work)
        return InvitationCreated(**reply.body, token=None if reply.replayed else token)

    async def withdraw(self, caller: Principal, invitation: UUID, client: Client) -> None:
        async with self._api(caller.actor(client)) as tx:
            found = await repository.lock_invitation(tx, caller.org_id, invitation)
            if found is None:
                raise NotFound
            caller.require("member:manage", found.team_id)
            await repository.withdraw(tx, caller.org_id, invitation)
            tx.audit("member.withdraw_invitation", "invitation", invitation)

    async def accept(self, caller: Principal, token: str, client: Client) -> Row[Any]:
        """Needs the token and an account with the invited address. The caller is not a member yet, so this
        runs with the system role."""
        async with self._system(caller.actor(client)) as tx:
            found = await repository.lock_by_token(tx, hash_token(token), caller.user_id)
            if found is None:
                message = "This invitation is not valid: used, withdrawn, too old or for another address"
                raise ValidationFailed("token", message, "INVITATION_INVALID")
            member = await repository.add_member(tx, found.org_id, caller.user_id, found.team_id, found.role)
            if member is None:
                raise InvalidState("You are a member already. Your role can be changed instead")
            await repository.accepted(tx, found.id)
            tx.actor = replace(tx.actor, org_id=found.org_id)
            tx.audit("member.join", "membership", member, detail={"invitation": str(found.id)})
            joined = await repository.lock_member(tx, found.org_id, member)
            if joined is None:
                raise NotFound
            return joined

    # ---- audit log
    async def audit_logs(
        self, caller: Principal, start: datetime | None, end: datetime | None, page: Page
    ) -> Slice:
        async with self._api(caller.actor()) as tx:
            rows = await repository.audit_logs(
                tx, caller.organization, start, end, page.limit + 1, page.after
            )
            return _cut(rows, page)
