import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test } from "vitest";
import { session } from "../api/session";
import { ada, membership, pathNow, show } from "../test-page";
import { granted, refused, serve } from "../test-server";
import { may } from "../ui/me";
import { Join, Register } from "./join";
import { Organizations } from "./organizations";
import { browserOf, Settings } from "./settings";
import { leftOf, Users } from "./users";

const user = userEvent.setup();
beforeEach(async () => {
  serve({ "/auth/refresh": granted() });
  await session.renew();
});

const TEAMS = [
  { id: "t1", name: "vision", fair_share_weight: 1, created_at: "2026-12-01T00:00:00Z" },
  { id: "t2", name: "language", fair_share_weight: 1, created_at: "2026-12-01T00:00:00Z" },
];
const MEMBERS = [
  membership("ada", "TEAM_MANAGER", "t1"),
  membership("bob", "ML_ENGINEER", "t1"),
  membership("cleo", "ML_ENGINEER", "t2"),
  membership("dan", "ORG_ADMIN"),
];
const base = {
  "/teams": { body: { items: TEAMS } },
  "/members": { body: { items: MEMBERS } },
  "/invitations": { body: { items: [] } },
};
const names = (label: string) =>
  [...screen.getByLabelText<HTMLSelectElement>(label).options].map((option) => option.text);

test("a role in a team covers this team only", () => {
  const manager = ada("TEAM_MANAGER", "t1");
  const which = (me: typeof manager) =>
    (["member:manage", "team:update", "job:create"] as const).map((permission) =>
      [undefined, "t1", "t2"].map((team) => may(me, permission, team)),
    );
  const own = [false, true, false];
  const all = [true, true, true];
  const none = [false, false, false];
  expect(which(manager)).toEqual([own, own, own]);
  expect(which(ada("ML_ENGINEER", "t1"))).toEqual([none, none, own]);
  expect(which(ada("VIEWER"))).toEqual([none, none, none]);
  expect(which(ada("ORG_ADMIN"))).toEqual([all, all, all]);
  expect(which(ada("SUPER"))).toEqual([all, all, all]);
});

test("a manager acts only on members of the own team, and nobody on themself", async () => {
  serve(base);
  show(<Users />, "/", ada("TEAM_MANAGER", "t1"));
  const actions = async (name: string) =>
    within(await screen.findByRole("row", { name: new RegExp(`^${name}`) })).queryAllByRole("button").length;
  expect([await actions("ada"), await actions("bob"), await actions("cleo"), await actions("dan")]).toEqual([
    0, 2, 0, 0,
  ]);
  await user.click(screen.getByRole("button", { name: "Invite somebody" }));
  expect(names("For")).toEqual(["Team vision"]);
  expect(names("Role")).toEqual(["ML Engineer", "Team Manager", "Viewer"]);
});

test("an invitation is a link that is shown once, with its token behind the #", async () => {
  const calls = serve({
    ...base,
    "/invitations": ({ method }) =>
      method === "POST" ? { status: 201, body: { id: "i", token: "s3cret" } } : { body: { items: [] } },
  });
  show(<Users />);
  await user.click(await screen.findByRole("button", { name: "Invite somebody" }));
  await user.type(screen.getByLabelText("Email address"), "new@example.test");
  expect(names("For")).toEqual(["Team vision", "Team language", "Whole organization"]);
  await user.selectOptions(screen.getByLabelText("For"), "Whole organization");
  expect(names("Role")).toEqual(["Organization Admin", "Viewer"]);
  expect(screen.getByLabelText<HTMLSelectElement>("Role").value).toBe("VIEWER"); // never by accident an admin
  await user.click(screen.getByRole("button", { name: "Create invitation" }));
  expect(await screen.findByText("http://localhost:41000/join#s3cret")).toBeTruthy();
  const post = calls.find((x) => x.method === "POST");
  expect(post?.body).toEqual({ email: "new@example.test", role: "VIEWER" });
  await user.click(screen.getByRole("button", { name: "Done" }));
  expect(screen.queryByText(/s3cret/)).toBeNull();
});

test("a refused change stays open and says why", async () => {
  const detail = "An organization needs at least one Organization Admin";
  const calls = serve({ ...base, "/members/m-dan-org": refused(409, "INVALID_STATE", { detail }) });
  show(<Users />);
  await user.click(await screen.findByRole("button", { name: "Remove dan" }));
  const dialog = within(screen.getByRole("dialog"));
  expect(calls.some((x) => x.method === "DELETE")).toBe(false); // only after the confirmation
  await user.click(dialog.getByRole("button", { name: "Remove" }));
  expect((await dialog.findByRole("alert")).textContent).toContain(detail);
  await user.click(dialog.getByRole("button", { name: "Cancel" }));
  expect(screen.queryByRole("dialog")).toBeNull();
});

const ORGANIZATION = {
  id: "org",
  name: "Org",
  slug: "org",
  status: "ACTIVE",
  fair_share_weight: 2,
  created_at: "2026-12-01T00:00:00Z",
};

test("the share and the status are changed only by those who may", async () => {
  const calls = serve({
    ...base,
    "/organizations": { body: { items: [ORGANIZATION] } },
    "/organizations/org": { body: ORGANIZATION },
    "/me": { body: ada("ORG_ADMIN") },
  });
  const { unmount } = show(<Organizations />);
  await user.click(await screen.findByRole("button", { name: "Change Org" }));
  const dialog = () => within(screen.getByRole("dialog"));
  expect([dialog().queryByLabelText("Share"), dialog().queryByLabelText("Status")]).toEqual([null, null]);
  await user.click(dialog().getByRole("button", { name: "Save" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(calls.find((x) => x.method === "PATCH")?.body).toEqual({ name: "Org" });
  unmount();

  const manager = show(<Organizations />, "/", ada("TEAM_MANAGER", "t1"));
  await user.click(await screen.findByRole("button", { name: "Change vision" }));
  expect(dialog().queryByLabelText("Share")).toBeNull();
  for (const name of ["Change language", "New team", "New organization", "Change Org"])
    expect(screen.queryByRole("button", { name, hidden: true })).toBeNull();
  manager.unmount();

  show(<Organizations />, "/", ada("SUPER"));
  await user.click(await screen.findByRole("button", { name: "Change Org" }));
  expect(dialog().getByLabelText<HTMLInputElement>("Share").value).toBe("2");
  await user.selectOptions(dialog().getByLabelText("Status"), "Suspended");
  expect(dialog().getByText(/cannot work in it any more/)).toBeTruthy();
});

const SESSIONS = [
  {
    id: "s1",
    current: true,
    user_agent: "x Chrome/1 Linux",
    created_at: "2026-12-26T00:00:00Z",
    expires_at: "2099-01-01T00:00:00Z",
  },
  {
    id: "s2",
    current: false,
    user_agent: null,
    created_at: "2026-12-26T00:00:00Z",
    expires_at: "2099-01-01T00:00:00Z",
  },
];

test("settings: other sessions can be ended, and a new API key is shown once", async () => {
  const calls = serve({
    ...base,
    "/me/sessions": { body: { items: SESSIONS } },
    "/me/sessions/s2": { status: 204 },
    "/api-keys": ({ method }) =>
      method === "POST"
        ? { status: 201, body: { key: { id: "k" }, secret: "nxk_secret" } }
        : { body: { items: [] } },
  });
  show(<Settings />, "/", ada("TEAM_MANAGER", "t1"));
  expect(await screen.findByText("Team Manager (vision)")).toBeTruthy();
  const current = await screen.findByRole("row", { name: /Chrome on Linux/ });
  expect(within(current).queryByRole("button")).toBeNull();
  await user.click(screen.getByRole("button", { name: "End the session of Unknown program" }));
  await user.click(screen.getByRole("button", { name: "End session" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(calls.some((x) => x.method === "DELETE" && x.path === "/me/sessions/s2")).toBe(true);

  await user.click(await screen.findByRole("button", { name: "New API key" }));
  expect(screen.queryByLabelText("apikey:manage")).toBeNull();
  await user.type(screen.getByLabelText("Name"), "nightly");
  await user.click(screen.getByLabelText("job:read"));
  await user.click(screen.getByRole("button", { name: "Create key" }));
  expect(await screen.findByText("nxk_secret")).toBeTruthy();
  const body = calls.find((x) => x.method === "POST")?.body as { expires_at: string };
  expect(body).toMatchObject({ name: "nightly", scopes: ["job:read"] });
  expect(Math.round((Date.parse(body.expires_at) - Date.now()) / 86_400_000)).toBe(90);
});

test("programs and remaining times in words", () => {
  const edge = "Mozilla/5.0 (Windows NT 10.0) Chrome/140 Safari/537 Edg/140";
  expect([edge, "Python-urllib/3.13", undefined].map(browserOf)).toEqual([
    "Edge on Windows",
    "Python-urllib/3.13",
    "Unknown program",
  ]);
  const now = Date.parse("2026-12-26T00:00:00Z");
  const left = ["2026-12-25T23:00:00Z", "2026-12-26T00:20:00Z", "2026-12-28T23:00:00Z"].map((x) =>
    leftOf(x, now),
  );
  expect(left).toEqual(["Ended", "1 hour", "2 days"]);
});

test("accepting an invitation enters the organization", async () => {
  const calls = serve({
    "/invitations/accept": { body: membership("ada", "VIEWER") },
    "/auth/refresh": granted("ada", 2),
  });
  show(<Join />, "/join#s3cret", ada("VIEWER"), "/join");
  expect(calls).toHaveLength(0); // only a click accepts
  await user.click(screen.getByRole("button", { name: "Accept the invitation" }));
  await waitFor(() => expect(pathNow()).toBe("/"));
  expect(calls.map((x) => [x.path, x.body])).toEqual([
    ["/invitations/accept", { token: "s3cret" }],
    ["/auth/refresh", { org_id: "org" }],
  ]);
  expect(session.choice).toEqual({ id: "org", byHeader: false });
});

test("a used invitation is explained, and a cut link too", async () => {
  const detail = "This invitation is not valid: used, withdrawn, too old or for another address";
  serve({
    "/invitations/accept": refused(422, "INVITATION_INVALID", {
      errors: [{ field: "token", code: "INVITATION_INVALID", message: detail }],
    }),
  });
  const { unmount } = show(<Join />, "/join#x", ada("VIEWER"), "/join");
  await user.click(screen.getByRole("button", { name: "Accept the invitation" }));
  expect((await screen.findByRole("alert")).textContent).toContain("used, withdrawn, too old");
  const again = screen.getByRole("button", { name: "Accept the invitation" });
  expect(again.getAttribute("aria-disabled")).not.toBe("true");
  unmount();
  show(<Join />, "/join", ada("VIEWER"), "/join");
  expect(screen.getByText("This link is not complete")).toBeTruthy();
});

test("a new account is logged in at once", async () => {
  const calls = serve({ "/auth/register": { status: 201, body: {} }, "/auth/login": granted("ada") });
  show(<Register toLogin={() => undefined} />);
  await user.type(screen.getByLabelText("Your name"), "Ada");
  await user.type(screen.getByLabelText("Email address"), "ada@example.test");
  await user.type(screen.getByLabelText("Password"), "correct horse battery{Enter}");
  await waitFor(() => expect(calls.map((x) => x.path)).toEqual(["/auth/register", "/auth/login"]));
  expect(calls[0]?.body).toEqual({
    display_name: "Ada",
    email: "ada@example.test",
    password: "correct horse battery",
  });
});
