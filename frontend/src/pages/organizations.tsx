import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, dataOf } from "../api/client";
import { meQuery, organizationsQuery, queuesQuery, teamsQuery, type Schemas } from "../api/queries";
import { count, words } from "../format";
import { Button, Field, Pick } from "../ui/controls";
import { FormDialog } from "../ui/dialog";
import { useNow } from "../ui/hooks";
import { may, useMe } from "../ui/me";
import { Failure, Loading, Moment, Notice, Page } from "../ui/page";
import { Section, Table } from "../ui/table";
import { textOf } from "./login";

type Organization = Schemas["Organization"];
type Team = Schemas["Team"];

export function Organizations() {
  const me = useMe();
  return (
    <Page title="Organizations">
      <All everywhere={me.user.is_super_admin} rename={me.permissions.includes("org:update")} />
      <Teams />
    </Page>
  );
}

/** A Super Admin sees all organizations, a member the own ones. */
function All({ everywhere, rename }: { everywhere: boolean; rename: boolean }) {
  const me = useMe();
  const query = useQuery(organizationsQuery());
  const now = useNow();
  const [open, setOpen] = useState<Organization | "new" | null>(null);
  const items = query.data?.items ?? [];
  return (
    <Section
      title={everywhere ? "All organizations" : "Your organization"}
      action={everywhere && <Button onClick={() => setOpen("new")}>New organization</Button>}
    >
      {query.isPending && <Loading what="organizations" />}
      {query.isError && !query.data && (
        <Failure what="organizations" error={query.error} retry={() => void query.refetch()} />
      )}
      {items.length > 0 && (
        <Table
          label="Organizations"
          columns={[
            "Name",
            "Short name",
            "Status",
            { text: "Share", end: true },
            { text: "Created", end: true },
            { text: "Actions", hidden: true },
          ]}
        >
          {items.map((x) => (
            <tr key={x.id}>
              <th scope="row">{x.name}</th>
              <td className="font-mono text-sm">{x.slug}</td>
              <td>{words(x.status)}</td>
              <td className="text-right">{x.fair_share_weight}</td>
              <td className="text-right whitespace-nowrap">
                <Moment time={x.created_at} now={now} />
              </td>
              <td className="text-right">
                {(everywhere || (rename && x.id === me.org_id)) && (
                  <Button aria-label={`Change ${x.name}`} onClick={() => setOpen(x)}>
                    Change
                  </Button>
                )}
              </td>
            </tr>
          ))}
        </Table>
      )}
      {open === "new" && <NewOrganization onClose={() => setOpen(null)} />}
      {open && open !== "new" && (
        <ChangeOrganization organization={open} everything={everywhere} onClose={() => setOpen(null)} />
      )}
    </Section>
  );
}

const SHARE = "Its part of the GPUs when several want them. Twice the number is twice the part.";
const shareOf = (form: FormData) => Number(textOf(form, "share"));

function Share({ value, hint = SHARE }: { value: number; hint?: string }) {
  return (
    <Field
      label="Share"
      name="share"
      type="number"
      required
      min={0.001}
      max={1000}
      step="any"
      defaultValue={value}
      hint={hint}
    />
  );
}

function useRefresh() {
  const client = useQueryClient();
  return async () => {
    await Promise.all(
      [organizationsQuery().queryKey, teamsQuery().queryKey, queuesQuery().queryKey, meQuery().queryKey].map(
        (queryKey) => client.invalidateQueries({ queryKey }),
      ),
    );
  };
}

function NewOrganization({ onClose }: { onClose: () => void }) {
  const refresh = useRefresh();
  const send = async (form: FormData) => {
    const body = {
      name: textOf(form, "name"),
      slug: textOf(form, "slug"),
      fair_share_weight: shareOf(form),
    };
    await dataOf(api.POST("/organizations", { body }));
    await refresh();
  };
  return (
    <FormDialog title="New organization" action="Create" send={send} onClose={onClose}>
      <Field label="Name" name="name" required minLength={2} maxLength={80} />
      <Field
        label="Short name"
        name="slug"
        required
        pattern="[a-z0-9][a-z0-9\-]{1,40}"
        title="Small letters, digits and hyphens"
        hint="Small letters, digits and hyphens. It cannot be changed later."
      />
      <Share value={1} />
    </FormDialog>
  );
}

function ChangeOrganization({
  organization,
  everything,
  onClose,
}: {
  organization: Organization;
  everything: boolean;
  onClose: () => void;
}) {
  const refresh = useRefresh();
  const [status, setStatus] = useState(organization.status);
  const send = async (form: FormData) => {
    const body = {
      name: textOf(form, "name"),
      ...(everything && { fair_share_weight: shareOf(form) }),
      ...(everything && status !== "DELETED" && status !== organization.status && { status }),
    };
    const params = { path: { org_id: organization.id } };
    await dataOf(api.PATCH("/organizations/{org_id}", { params, body }));
    await refresh();
  };
  return (
    <FormDialog title={`Change ${organization.name}`} action="Save" send={send} onClose={onClose}>
      <Field
        label="Name"
        name="name"
        required
        minLength={2}
        maxLength={80}
        defaultValue={organization.name}
      />
      {everything && (
        <>
          <Pick
            label="Status"
            value={status}
            onChange={(event) => setStatus(event.target.value as Organization["status"])}
            options={[
              ["ACTIVE", "Active"],
              ["SUSPENDED", "Suspended"],
            ]}
          />
          {status === "SUSPENDED" && organization.status !== "SUSPENDED" && (
            <p className="text-warn font-medium">
              Its members cannot work in it any more, until it is active again.
            </p>
          )}
          <Share value={organization.fair_share_weight} />
        </>
      )}
    </FormDialog>
  );
}

function Teams() {
  const me = useMe();
  const query = useQuery(teamsQuery());
  const now = useNow();
  const [open, setOpen] = useState<Team | "new" | null>(null);
  const items = query.data?.items ?? [];
  return (
    <Section
      title="Teams"
      note={items.length > 0 && count(items.length, "team")}
      action={
        me.permissions.includes("team:create") &&
        query.data && <Button onClick={() => setOpen("new")}>New team</Button>
      }
    >
      {query.isPending && <Loading what="teams" />}
      {query.isError && !query.data && (
        <Failure what="teams" error={query.error} retry={() => void query.refetch()} />
      )}
      {query.data && items.length === 0 && (
        <Notice title="There is no team yet">Jobs belong to a team, so create one first.</Notice>
      )}
      {items.length > 0 && (
        <Table
          label="Teams"
          wide="min-w-[30rem]"
          columns={[
            "Team",
            { text: "Share", end: true },
            { text: "Created", end: true },
            { text: "Actions", hidden: true },
          ]}
        >
          {items.map((team) => (
            <tr key={team.id}>
              <th scope="row">{team.name}</th>
              <td className="text-right">{team.fair_share_weight}</td>
              <td className="text-right whitespace-nowrap">
                <Moment time={team.created_at} now={now} />
              </td>
              <td className="text-right">
                {may(me, "team:update", team.id) && (
                  <Button aria-label={`Change ${team.name}`} onClick={() => setOpen(team)}>
                    Change
                  </Button>
                )}
              </td>
            </tr>
          ))}
        </Table>
      )}
      {open && <EditTeam team={open === "new" ? null : open} onClose={() => setOpen(null)} />}
    </Section>
  );
}

function EditTeam({ team, onClose }: { team: Team | null; onClose: () => void }) {
  const me = useMe();
  const refresh = useRefresh();
  // The share of a team is for the organization to decide, not for the team.
  const share = may(me, "team:update");
  const send = async (form: FormData) => {
    const body = { name: textOf(form, "name"), ...(share && { fair_share_weight: shareOf(form) }) };
    if (team) await dataOf(api.PATCH("/teams/{team_id}", { params: { path: { team_id: team.id } }, body }));
    else await dataOf(api.POST("/teams", { body }));
    await refresh();
  };
  return (
    <FormDialog
      title={team ? `Change ${team.name}` : "New team"}
      action={team ? "Save" : "Create"}
      send={send}
      onClose={onClose}
    >
      <Field
        label="Name"
        name="name"
        required
        minLength={2}
        maxLength={80}
        defaultValue={team?.name}
        {...(!team && { hint: "The team also gets a queue with this name." })}
      />
      {share && <Share value={team?.fair_share_weight ?? 1} />}
    </FormDialog>
  );
}
