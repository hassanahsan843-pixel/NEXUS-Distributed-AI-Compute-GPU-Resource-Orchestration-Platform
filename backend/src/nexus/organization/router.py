"""HTTP endpoints of organizations, teams, members, invitations and the audit log."""

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Header, Query, Response
from pydantic import AwareDatetime, BaseModel

from nexus.organization.schemas import (
    AuditPage,
    InvitationAccept,
    InvitationCreate,
    InvitationCreated,
    InvitationPage,
    MemberPage,
    MembershipUpdate,
    Organization,
    OrganizationCreate,
    OrganizationPage,
    OrganizationUpdate,
    Team,
    TeamCreate,
    TeamPage,
    TeamUpdate,
)
from nexus.organization.service import Organizations, Slice
from nexus.platform.http import Caller, FromClient, Membership, Paging, cursor_of, needs, problems

Key = Annotated[str | None, Header(alias="Idempotency-Key", min_length=8, max_length=128, pattern="^[!-~]+$")]


def _page[P: BaseModel](form: type[P], found: Slice) -> P:
    rows, last = found
    page = {"items": rows, "next_cursor": cursor_of(last) if last else None}
    return form.model_validate(page, from_attributes=True)


def _operation(name: str, summary: str, permission: str, *errors: int) -> dict[str, Any]:
    return {
        "operation_id": name,
        "summary": summary,
        "openapi_extra": needs(permission),
        "responses": problems(*errors),
        "response_model_exclude_none": True,
    }


def create_router(service: Organizations) -> APIRouter:
    router = APIRouter(tags=["Organizations"])
    listing = (400, 401, 403, 429)
    creating = (400, 401, 403, 409, 422, 429)
    changing = (400, 401, 403, 404, 409, 422, 429)
    deleting = (401, 403, 404, 409, 429)

    @router.get(
        "/organizations",
        **_operation("listOrganizations", "List organizations the caller can see", "org:read", *listing),
    )
    async def organizations(caller: Caller, page: Paging) -> OrganizationPage:
        return _page(OrganizationPage, await service.list(caller, page))

    @router.post(
        "/organizations",
        status_code=201,
        **_operation("createOrganization", "Create an organization", "org:create", *creating),
    )
    async def create_organization(
        data: OrganizationCreate, caller: Caller, client: FromClient
    ) -> Organization:
        made = await service.create(caller, data, client)
        return Organization.model_validate(made, from_attributes=True)

    @router.get(
        "/organizations/{org_id}",
        **_operation("getOrganization", "Organization details", "org:read", 401, 403, 404, 429),
    )
    async def organization(org_id: UUID, caller: Caller, client: FromClient) -> Organization:
        found = await service.get(caller, org_id, client)
        return Organization.model_validate(found, from_attributes=True)

    @router.patch(
        "/organizations/{org_id}",
        **_operation("updateOrganization", "Change an organization", "org:update", *changing),
    )
    async def update_organization(
        org_id: UUID, data: OrganizationUpdate, caller: Caller, client: FromClient
    ) -> Organization:
        changed = await service.update(caller, org_id, data, client)
        return Organization.model_validate(changed, from_attributes=True)

    @router.get("/teams", **_operation("listTeams", "List teams", "org:read", *listing))
    async def teams(caller: Caller, page: Paging) -> TeamPage:
        return _page(TeamPage, await service.teams(caller, page))

    @router.post(
        "/teams", status_code=201, **_operation("createTeam", "Create a team", "team:create", *creating)
    )
    async def create_team(data: TeamCreate, caller: Caller, client: FromClient, key: Key = None) -> Team:
        return Team.model_validate((await service.create_team(caller, data, key, client)).body)

    @router.patch("/teams/{team_id}", **_operation("updateTeam", "Change a team", "team:update", *changing))
    async def update_team(team_id: UUID, data: TeamUpdate, caller: Caller, client: FromClient) -> Team:
        changed = await service.update_team(caller, team_id, data, client)
        return Team.model_validate(changed, from_attributes=True)

    @router.get("/members", **_operation("listMembers", "List members and roles", "org:read", *listing))
    async def members(caller: Caller, page: Paging) -> MemberPage:
        return _page(MemberPage, await service.members(caller, page))

    @router.patch(
        "/members/{membership_id}",
        **_operation("updateMember", "Change a role", "member:manage", *changing),
    )
    async def update_member(
        membership_id: UUID, data: MembershipUpdate, caller: Caller, client: FromClient
    ) -> Membership:
        return Membership(**await service.change_role(caller, membership_id, data.role, client))

    @router.delete(
        "/members/{membership_id}",
        status_code=204,
        **_operation("removeMember", "Remove a member", "member:manage", *deleting),
    )
    async def remove_member(membership_id: UUID, caller: Caller, client: FromClient) -> None:
        await service.remove_member(caller, membership_id, client)

    @router.get(
        "/invitations",
        **_operation("listInvitations", "List open invitations", "member:manage", *listing),
    )
    async def invitations(caller: Caller, page: Paging) -> InvitationPage:
        return _page(InvitationPage, await service.invitations(caller, page))

    @router.post(
        "/invitations",
        status_code=201,
        **_operation("createInvitation", "Invite a user", "member:manage", *creating),
    )
    async def invite(
        data: InvitationCreate, caller: Caller, client: FromClient, response: Response, key: Key = None
    ) -> InvitationCreated:
        response.headers["Cache-Control"] = "no-store"
        return await service.invite(caller, data, key, client)

    @router.post(
        "/invitations/accept",
        **_operation("acceptInvitation", "Accept an invitation", "self", *creating),
    )
    async def accept(data: InvitationAccept, caller: Caller, client: FromClient) -> Membership:
        joined = await service.accept(caller, data.token, client)
        return Membership.model_validate(joined, from_attributes=True)

    @router.delete(
        "/invitations/{invitation_id}",
        status_code=204,
        **_operation("revokeInvitation", "Withdraw an invitation", "member:manage", *deleting),
    )
    async def withdraw(invitation_id: UUID, caller: Caller, client: FromClient) -> None:
        await service.withdraw(caller, invitation_id, client)

    @router.get("/audit-logs", **_operation("listAuditLogs", "Search the audit log", "audit:read", *listing))
    async def audit_logs(
        caller: Caller,
        page: Paging,
        start: Annotated[AwareDatetime | None, Query(alias="from")] = None,
        end: Annotated[AwareDatetime | None, Query(alias="to")] = None,
    ) -> AuditPage:
        return _page(AuditPage, await service.audit_logs(caller, start, end, page))

    return router
