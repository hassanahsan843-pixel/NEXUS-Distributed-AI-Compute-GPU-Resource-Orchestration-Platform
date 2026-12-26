import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, dataOf } from "../api/client";
import { invitationsQuery, membersQuery, teamsQuery, type Schemas } from "../api/queries";
import { count } from "../format";
import { Button, Field, Pick } from "../ui/controls";
import { FormDialog, Once } from "../ui/dialog";
import { useNow } from "../ui/hooks";
import { may, useMe } from "../ui/me";
import { Failure, Loading, Notice, Page } from "../ui/page";
import { Section, Table } from "../ui/table";
import { textOf } from "./login";

type Member = Schemas["Membership"];
type Invitation = Schemas["Invitation"];
type Role = Member["role"];

export const ROLES: Record<Role, [name: string, does: string]> = {
  ORG_ADMIN: ["Organization Admin", "Manages teams, members and everything in the organization"],
  TEAM_MANAGER: ["Team Manager", "Manages the members, jobs and queues of a team"],
  ML_ENGINEER: ["ML Engineer", "Submits jobs for a team"],
  VIEWER: ["Viewer", "Sees everything of a team or of the organization, and changes nothing"],
};
const OF_A_TEAM: readonly Role[] = ["ML_ENGINEER", "TEAM_MANAGER", "VIEWER"];
const OF_THE_ORGANIZATION: readonly Role[] = ["ORG_ADMIN", "VIEWER"];
const rolesFor = (team: string | undefined) => (team ? OF_A_TEAM : OF_THE_ORGANIZATION);

export function Users() {
  const me = useMe();
  const members = useQuery(membersQuery());
  const teams = useQuery(teamsQuery());
  const [open, setOpen] = useState<{ member: Member; action: "change" | "remove" } | "invite" | null>(null);
  const items = members.data?.items ?? [];
  const team = (id: string | null | undefined) =>
    id ? (teams.data?.items.find((x) => x.id === id)?.name ?? "") : "Whole organization";
  const invites = me.permissions.includes("member:manage");
  return (
    <Page
      title="Users"
      summary={items.length > 0 && count(new Set(items.map((x) => x.user_id)).size, "person", "people")}
      tools={
        invites &&
        members.data && (
          <Button kind="primary" onClick={() => setOpen("invite")}>
            Invite somebody
          </Button>
        )
      }
    >
      {members.isPending && <Loading what="members" />}
      {members.isError && !members.data && (
        <Failure what="members" error={members.error} retry={() => void members.refetch()} />
      )}
      {members.data && items.length === 0 && (
        <Notice title="This organization has no member yet">Invite the first one.</Notice>
      )}
      {items.length > 0 && (
        <Table label="Members" columns={["Person", "Role", "Team", { text: "Actions", hidden: true }]}>
          {items.map((member) => (
            <tr key={member.id}>
              <th scope="row">
                {member.display_name}
                <span className="text-soft block text-sm font-normal">{member.email}</span>
              </th>
              <td>{ROLES[member.role][0]}</td>
              <td>{team(member.team_id)}</td>
              <td className="text-right">
                {member.user_id === me.user.id ? (
                  <span className="text-soft text-sm">You</span>
                ) : (
                  may(me, "member:manage", member.team_id ?? undefined) && (
                    <span className="inline-flex gap-2">
                      <Button
                        aria-label={`Change role of ${member.display_name}`}
                        onClick={() => setOpen({ member, action: "change" })}
                      >
                        Change role
                      </Button>
                      <Button
                        aria-label={`Remove ${member.display_name}`}
                        onClick={() => setOpen({ member, action: "remove" })}
                      >
                        Remove
                      </Button>
                    </span>
                  )
                )}
              </td>
            </tr>
          ))}
        </Table>
      )}
      {invites && members.data && <Invitations team={team} />}
      {open === "invite" && <Invite teams={teams.data?.items ?? []} onClose={() => setOpen(null)} />}
      {open && open !== "invite" && open.action === "change" && (
        <ChangeRole member={open.member} onClose={() => setOpen(null)} />
      )}
      {open && open !== "invite" && open.action === "remove" && (
        <Remove member={open.member} place={team(open.member.team_id)} onClose={() => setOpen(null)} />
      )}
    </Page>
  );
}

function useRefresh() {
  const client = useQueryClient();
  return async () => {
    await Promise.all(
      [membersQuery().queryKey, invitationsQuery().queryKey].map((queryKey) =>
        client.invalidateQueries({ queryKey }),
      ),
    );
  };
}

function ChangeRole({ member, onClose }: { member: Member; onClose: () => void }) {
  const refresh = useRefresh();
  const [role, setRole] = useState(member.role);
  const send = async () => {
    const params = { path: { membership_id: member.id } };
    await dataOf(api.PATCH("/members/{membership_id}", { params, body: { role } }));
    await refresh();
  };
  return (
    <FormDialog title={`Role of ${member.display_name}`} action="Save" send={send} onClose={onClose}>
      <Pick
        label="Role"
        value={role}
        onChange={(event) => setRole(event.target.value as Role)}
        options={rolesFor(member.team_id ?? undefined).map((x) => [x, ROLES[x][0]] as const)}
        hint={ROLES[role][1]}
      />
      <p className="text-soft text-sm">
        Open invitations from this person become void. The change counts from the next click on.
      </p>
    </FormDialog>
  );
}

function Remove({ member, place, onClose }: { member: Member; place: string; onClose: () => void }) {
  const refresh = useRefresh();
  const send = async () => {
    const params = { path: { membership_id: member.id } };
    await dataOf(api.DELETE("/members/{membership_id}", { params }));
    await refresh();
  };
  return (
    <FormDialog title={`Remove ${member.display_name}?`} action="Remove" send={send} onClose={onClose}>
      <p>
        {member.email} loses the role {ROLES[member.role][0]} ({place}) at once. API keys of this person in
        this organization and open invitations from them become void. Submitted jobs stay.
      </p>
    </FormDialog>
  );
}

/** The platform sends no e-mail, so the administrator passes the link on. The token stands behind the #,
 * which a browser never sends to a server. */
export const linkOf = (token: string) => `${window.location.origin}/join#${token}`;

const EVERYWHERE = "all";

function Invite({ teams, onClose }: { teams: Schemas["Team"][]; onClose: () => void }) {
  const me = useMe();
  const refresh = useRefresh();
  const everywhere = may(me, "member:manage");
  const mine = teams.filter((team) => may(me, "member:manage", team.id));
  const [place, setPlace] = useState(mine[0]?.id ?? EVERYWHERE);
  const [role, setRole] = useState<Role>(mine.length > 0 ? "ML_ENGINEER" : "VIEWER");
  const [made, setMade] = useState<{ email: string; token: string } | null>(null);
  const roles = rolesFor(place === EVERYWHERE ? undefined : place);
  const send = async (form: FormData) => {
    const email = textOf(form, "email").trim();
    const body = { email, role, ...(place !== EVERYWHERE && { team_id: place }) };
    const { token } = await dataOf(api.POST("/invitations", { body }));
    await refresh();
    setMade({ email, token: token ?? "" });
  };
  if (made)
    return (
      <Once title="The invitation is ready" value={linkOf(made.token)} onClose={onClose}>
        <p>
          Send this link to {made.email}. It works once, within 7 days, and only for an account with this
          address.
        </p>
      </Once>
    );
  return (
    <FormDialog title="Invite somebody" action="Create invitation" send={send} onClose={onClose} stay>
      <Field label="Email address" name="email" type="email" required maxLength={254} />
      <Pick
        label="For"
        value={place}
        onChange={(event) => {
          const next = event.target.value;
          setPlace(next);
          const possible = rolesFor(next === EVERYWHERE ? undefined : next);
          if (!possible.includes(role)) setRole("VIEWER");
        }}
        options={[
          ...mine.map((x) => [x.id, `Team ${x.name}`] as const),
          ...(everywhere ? [[EVERYWHERE, "Whole organization"] as const] : []),
        ]}
      />
      <Pick
        label="Role"
        value={role}
        onChange={(event) => setRole(event.target.value as Role)}
        options={roles.map((x) => [x, ROLES[x][0]] as const)}
        hint={ROLES[role][1]}
      />
    </FormDialog>
  );
}

function Invitations({ team }: { team: (id: string | null | undefined) => string }) {
  const query = useQuery(invitationsQuery());
  const refresh = useRefresh();
  const now = useNow();
  const [open, setOpen] = useState<Invitation | null>(null);
  const items = query.data?.items ?? [];
  const withdraw = async () => {
    if (!open) return;
    const params = { path: { invitation_id: open.id } };
    await dataOf(api.DELETE("/invitations/{invitation_id}", { params }));
    await refresh();
  };
  return (
    <Section title="Open invitations">
      {query.isPending && <Loading what="invitations" />}
      {query.isError && !query.data && (
        <Failure what="invitations" error={query.error} retry={() => void query.refetch()} />
      )}
      {query.data && items.length === 0 && <p className="text-soft">There is none.</p>}
      {items.length > 0 && (
        <Table
          label="Open invitations"
          columns={["Email address", "Role", "Team", "Valid for", { text: "Actions", hidden: true }]}
        >
          {items.map((x) => (
            <tr key={x.id}>
              <th scope="row">{x.email}</th>
              <td>{ROLES[x.role][0]}</td>
              <td>{team(x.team_id)}</td>
              <td>{leftOf(x.expires_at, now)}</td>
              <td className="text-right">
                <Button aria-label={`Withdraw the invitation of ${x.email}`} onClick={() => setOpen(x)}>
                  Withdraw
                </Button>
              </td>
            </tr>
          ))}
        </Table>
      )}
      {open && (
        <FormDialog
          title="Withdraw the invitation?"
          action="Withdraw"
          send={withdraw}
          onClose={() => setOpen(null)}
        >
          <p>The link for {open.email} stops working at once.</p>
        </FormDialog>
      )}
    </Section>
  );
}

export function leftOf(end: string, now: number): string {
  const hours = (Date.parse(end) - now) / 3_600_000;
  if (hours <= 0) return "Ended";
  return hours < 24 ? count(Math.ceil(hours), "hour") : count(Math.floor(hours / 24), "day");
}
