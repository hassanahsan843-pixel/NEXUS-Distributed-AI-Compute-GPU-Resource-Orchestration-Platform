import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, dataOf } from "../api/client";
import { apiKeysQuery, membersQuery, sessionsQuery, teamsQuery, type Schemas } from "../api/queries";
import { Button, Check, Field, Pick } from "../ui/controls";
import { FormDialog, Once } from "../ui/dialog";
import { useNow } from "../ui/hooks";
import { useMe } from "../ui/me";
import { Failure, Loading, Moment, Page } from "../ui/page";
import { Facts, Section, Table } from "../ui/table";
import { textOf } from "./login";
import { PasswordForm } from "./password";
import { leftOf, ROLES } from "./users";

type ApiKey = Schemas["ApiKey"];
type Session = Schemas["Session"];

export function Settings() {
  const me = useMe();
  const teams = useQuery({ ...teamsQuery(), enabled: Boolean(me.org_id) });
  const [changed, setChanged] = useState(false);
  const roles = me.memberships.map((x) => {
    const team = teams.data?.items.find((t) => t.id === x.team_id)?.name;
    return team ? `${ROLES[x.role][0]} (${team})` : ROLES[x.role][0];
  });
  return (
    <Page title="Settings">
      <Section title="Profile">
        <Facts
          items={[
            ["Name", me.user.display_name],
            ["Email address", me.user.email],
            ["Role", me.user.is_super_admin ? "Super Admin" : roles.join(", ") || "None"],
          ]}
        />
      </Section>
      <Section title="Password" note="After a change, all your other sessions end.">
        <div className="border-line bg-panel max-w-md rounded-md border p-4">
          {changed ? (
            <p role="status">Your password is changed.</p>
          ) : (
            <PasswordForm email={me.user.email} current="Current password" done={() => setChanged(true)} />
          )}
        </div>
      </Section>
      <Sessions />
      <Keys />
    </Page>
  );
}

/** "Firefox on Windows", as well as the browser tells it. */
export function browserOf(agent: string | null | undefined): string {
  if (!agent) return "Unknown program";
  const known = (list: readonly (readonly [RegExp, string])[]) =>
    list.find(([sign]) => sign.test(agent))?.[1];
  const browser = known([
    [/Edg\//, "Edge"],
    [/OPR\//, "Opera"],
    [/Firefox\//, "Firefox"],
    [/Chrome\//, "Chrome"],
    [/Safari\//, "Safari"],
  ]);
  const system = known([
    [/Windows/, "Windows"],
    [/Android/, "Android"],
    [/iPhone|iPad/, "iOS"],
    [/Mac OS X/, "macOS"],
    [/Linux/, "Linux"],
  ]);
  if (!browser) return agent.slice(0, 80);
  return system ? `${browser} on ${system}` : browser;
}

function Sessions() {
  const query = useQuery(sessionsQuery());
  const client = useQueryClient();
  const now = useNow();
  const [open, setOpen] = useState<Session | null>(null);
  const items = query.data?.items ?? [];
  const end = async () => {
    if (!open) return;
    await dataOf(api.DELETE("/me/sessions/{session_id}", { params: { path: { session_id: open.id } } }));
    await client.invalidateQueries({ queryKey: sessionsQuery().queryKey });
  };
  return (
    <Section
      title="Sessions"
      note="Where you are logged in. End what you do not know, and change your password."
    >
      {query.isPending && <Loading what="sessions" />}
      {query.isError && !query.data && (
        <Failure what="sessions" error={query.error} retry={() => void query.refetch()} />
      )}
      {items.length > 0 && (
        <Table
          label="Sessions"
          wide="min-w-[34rem]"
          columns={["Browser", "Logged in", "Ends in", { text: "Actions", hidden: true }]}
        >
          {items.map((x) => (
            <tr key={x.id}>
              <th scope="row">{browserOf(x.user_agent)}</th>
              <td>
                <Moment time={x.created_at} now={now} />
              </td>
              <td>{leftOf(x.expires_at, now)}</td>
              <td className="text-right">
                {x.current ? (
                  <span className="text-soft text-sm">This session</span>
                ) : (
                  <Button
                    aria-label={`End the session of ${browserOf(x.user_agent)}`}
                    onClick={() => setOpen(x)}
                  >
                    End
                  </Button>
                )}
              </td>
            </tr>
          ))}
        </Table>
      )}
      {open && (
        <FormDialog title="End this session?" action="End session" send={end} onClose={() => setOpen(null)}>
          <p>{browserOf(open.user_agent)} is logged out at once.</p>
        </FormDialog>
      )}
    </Section>
  );
}

function Keys() {
  const me = useMe();
  const query = useQuery(apiKeysQuery());
  const members = useQuery(membersQuery());
  const client = useQueryClient();
  const now = useNow();
  const [open, setOpen] = useState<ApiKey | "new" | null>(null);
  const items = query.data?.items ?? [];
  const refresh = () => client.invalidateQueries({ queryKey: apiKeysQuery().queryKey });
  const revoke = async () => {
    if (!open || open === "new") return;
    await dataOf(api.DELETE("/api-keys/{api_key_id}", { params: { path: { api_key_id: open.id } } }));
    await refresh();
  };
  return (
    <Section
      title="API keys"
      note="For scripts and programs, in this organization only."
      action={query.data && <Button onClick={() => setOpen("new")}>New API key</Button>}
    >
      {query.isPending && <Loading what="API keys" />}
      {query.isError && !query.data && (
        <Failure what="API keys" error={query.error} retry={() => void query.refetch()} />
      )}
      {query.data && items.length === 0 && <p className="text-soft">There is none.</p>}
      {items.length > 0 && (
        <Table
          label="API keys"
          columns={["Name", "Owner", "May", "Last used", "Valid for", { text: "Actions", hidden: true }]}
        >
          {items.map((key) => (
            <tr key={key.id}>
              <th scope="row">
                {key.name}
                <span className="text-soft block font-mono text-xs font-normal">{key.prefix}</span>
              </th>
              <td>
                {key.user_id === me.user.id
                  ? "You"
                  : (members.data?.items.find((x) => x.user_id === key.user_id)?.display_name ?? "")}
              </td>
              <td className="max-w-64 font-mono text-xs break-words">{key.scopes.join(", ")}</td>
              <td>{key.last_used_at ? <Moment time={key.last_used_at} now={now} /> : "Never"}</td>
              <td>{key.expires_at ? leftOf(key.expires_at, now) : "No end"}</td>
              <td className="text-right">
                <Button aria-label={`Revoke ${key.name}`} onClick={() => setOpen(key)}>
                  Revoke
                </Button>
              </td>
            </tr>
          ))}
        </Table>
      )}
      {open === "new" && <NewKey refresh={refresh} onClose={() => setOpen(null)} />}
      {open && open !== "new" && (
        <FormDialog
          title={`Revoke ${open.name}?`}
          action="Revoke"
          send={revoke}
          onClose={() => setOpen(null)}
        >
          <p>Programs that use this key are refused at once. This cannot be undone.</p>
        </FormDialog>
      )}
    </Section>
  );
}

const DAY = 86_400_000;

function NewKey({ refresh, onClose }: { refresh: () => Promise<void>; onClose: () => void }) {
  const me = useMe();
  const [secret, setSecret] = useState<string | null>(null);
  const send = async (form: FormData) => {
    const days = Number(textOf(form, "days"));
    const made = await dataOf(
      api.POST("/api-keys", {
        body: {
          name: textOf(form, "name"),
          scopes: form.getAll("scope").map(String),
          ...(days > 0 && { expires_at: new Date(Date.now() + days * DAY).toISOString() }),
        },
      }),
    );
    await refresh();
    setSecret(made.secret ?? "");
  };
  if (secret !== null)
    return (
      <Once title="The new API key" value={secret} onClose={onClose}>
        <p>
          A program sends it in the header <code className="font-mono text-sm">X-API-Key</code>. Keep it like
          a password.
        </p>
      </Once>
    );
  return (
    <FormDialog title="New API key" action="Create key" send={send} onClose={onClose} stay>
      <Field
        label="Name"
        name="name"
        required
        maxLength={80}
        hint="What it is for, for example nightly training"
      />
      <Pick
        label="Valid for"
        name="days"
        defaultValue="90"
        options={[
          ["30", "30 days"],
          ["90", "90 days"],
          ["365", "1 year"],
          ["0", "No end"],
        ]}
      />
      <fieldset className="grid gap-2">
        <legend className="font-medium">What it may do</legend>
        <div className="border-line grid max-h-52 gap-x-4 gap-y-1 overflow-y-auto rounded-sm border p-3 font-mono text-sm sm:grid-cols-2">
          {me.permissions
            .filter((x) => x !== "apikey:manage") // no key can make other keys
            .map((x) => (
              <Check key={x} label={x} name="scope" value={x} />
            ))}
        </div>
      </fieldset>
    </FormDialog>
  );
}
