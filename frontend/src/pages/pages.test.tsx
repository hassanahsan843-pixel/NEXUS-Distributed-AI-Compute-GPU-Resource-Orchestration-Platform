import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { MemoryRouter, useLocation } from "react-router";
import { beforeEach, expect, test } from "vitest";
import { createQueryClient, type Gpu, type Job, type Node } from "../api/queries";
import { session } from "../api/session";
import { granted, refused, serve } from "../test-server";
import { Gpus, totalsOf } from "./gpus";
import { gpusOf, Jobs, reasonOf } from "./jobs";
import { Login } from "./login";
import { NewPassword } from "./password";

const GiB = 2 ** 30;
const user = userEvent.setup();

beforeEach(async () => {
  serve({ "/auth/refresh": granted() });
  await session.renew();
});

const Address = () => <output>{useLocation().search}</output>;

function show(page: ReactNode, address = "/") {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter initialEntries={[address]}>
        {page}
        <Address />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

let number = 0;
const gpu = (more: Partial<Gpu> = {}): Gpu => ({
  id: `gpu-${++number}`,
  node_id: "n",
  uuid: "u",
  index: 0,
  model: "A100",
  memory_total_bytes: 80 * GiB,
  memory_used_bytes: 20 * GiB,
  utilization_pct: 50,
  temperature_c: 61.4,
  health: "HEALTHY",
  allocated: false,
  simulated: false,
  ...more,
});
const node = (hostname: string, gpus: Gpu[], more: Partial<Node> = {}): Node => ({
  id: hostname,
  pool_id: "p",
  hostname,
  state: "READY",
  cordoned: false,
  simulated: false,
  labels: {},
  cpu_millis: { total: 1, allocatable: 1, allocated: 0 },
  memory_bytes: { total: 1, allocatable: 1, allocated: 0 },
  network: [],
  gpus,
  heartbeat_age_seconds: 2,
  ...more,
});
const silent = { utilization_pct: undefined, memory_used_bytes: undefined, temperature_c: undefined };
const without = (x: Gpu): Gpu => JSON.parse(JSON.stringify({ ...x, ...silent })) as Gpu;
const row = async (name: string) => {
  const found = (await screen.findByRole("heading", { name })).closest("li");
  if (!found) throw new Error(`no row for ${name}`);
  return within(found);
};
const nodes = (...items: Node[]) => serve({ "/nodes": { body: { items } } });

test("capacity, allocated and utilized are counted separately", () => {
  const all = [
    node("a", [gpu({ allocated: true, utilization_pct: 100 }), without(gpu())]),
    node("b", [gpu({ utilization_pct: 0, health: "DEGRADED" })]),
    node("lost", [gpu({ utilization_pct: 90 })], { state: "LOST" }),
  ];
  expect(totalsOf(all)).toEqual({ gpus: 4, healthy: 2, allocated: 1, measured: 2, busy: 50 });
});

test("a value that a GPU does not report is not shown as zero", async () => {
  nodes(node("a", [without(gpu())]));
  show(<Gpus />);
  const a = await row("a");
  expect(a.getAllByText("Not available")).toHaveLength(2);
  expect(a.getByText("No temperature")).toBeTruthy();
  expect(a.queryByText(/%|°C|\b0\b.*GiB/)).toBeNull();
  expect(screen.getByText("no GPU reports it")).toBeTruthy();
});

test("every simulated node and GPU has the mark, and only those", async () => {
  const twice = [gpu({ simulated: true }), gpu({ simulated: true, index: 1 })];
  nodes(node("sim", twice, { simulated: true }), node("real", [gpu()]));
  show(<Gpus />);
  const sim = await row("sim");
  expect([sim.getAllByText("Simulated").length, sim.getAllByText("Sim").length]).toEqual([1, 2]);
  expect((await row("real")).queryByText(/^Sim/)).toBeNull();
});

test("old values show their age", async () => {
  nodes(
    node("lost", [gpu()], { state: "LOST", heartbeat_age_seconds: 300 }),
    node("late", [gpu()], { heartbeat_age_seconds: 40 }),
    node("fresh", [gpu()]),
    node("removed", [gpu()], { state: "REMOVED" }),
  );
  show(<Gpus />);
  expect((await row("lost")).getByText("Last values, 5 min old")).toBeTruthy();
  expect((await row("late")).getByText("Last values, 40 s old")).toBeTruthy();
  expect((await row("fresh")).queryByText(/Last values/)).toBeNull();
  expect(screen.queryByRole("heading", { name: "removed" })).toBeNull();
});

test("the filter is in the address and can be cleared", async () => {
  nodes(node("a", [gpu(), gpu({ index: 1, health: "UNHEALTHY" })]), node("b", [gpu({ model: "T4" })]));
  show(<Gpus />, "/?health=UNHEALTHY");
  const a = await row("a");
  expect(a.getByText("GPU 1")).toBeTruthy();
  expect(a.queryByText("GPU 0")).toBeNull();
  expect(screen.queryByRole("heading", { name: "b" })).toBeNull();
  await user.selectOptions(screen.getByLabelText("Model"), "T4");
  expect(screen.getByText("No GPU matches the filter")).toBeTruthy();
  expect(screen.getByText("?health=UNHEALTHY&model=T4")).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Show all" }));
  expect(await screen.findByRole("heading", { name: "b" })).toBeTruthy();
  expect(document.querySelector("output")?.textContent).toBe("");
});

test("an unknown filter in the address is ignored", async () => {
  nodes(node("a", [gpu()]));
  show(<Gpus />, "/?health=nonsense");
  expect(await screen.findByRole("heading", { name: "a" })).toBeTruthy();
});

test("without a node the page says how to get one", async () => {
  nodes();
  show(<Gpus />);
  expect(await screen.findByText("task sim")).toBeTruthy();
});

const spec = { resources: { gpu: 2 }, distributed: { nodes: 1 }, scheduling: { priority: "HIGH" } };
const job = (more: object = {}) =>
  ({
    id: `job-${++number}`,
    name: "classifier",
    type: "TRAINING",
    state: "QUEUED",
    reason_text: "The job waits",
    spec,
    simulated: false,
    submitted_at: new Date().toISOString(),
    ...more,
  }) as unknown as Job;

test("the reason of a job is told in words", () => {
  expect(reasonOf(job({ queue_position: 4 }))).toBe("The job waits. Position 4 in its queue");
  expect(reasonOf(job({ reason_text: undefined, reason: "OUT_OF_MEMORY" }))).toBe("Out of memory");
  expect(reasonOf(job({ reason_text: undefined }))).toBe("–");
  expect(gpusOf(job().spec)).toBe("2");
  expect(gpusOf(job({ spec: { ...spec, distributed: { nodes: 4 } } }).spec)).toBe("4 × 2");
});

test("TC-SEC-16: a script in the name of a job is shown as text", async () => {
  const name = "<img src=x onerror=alert(1)><script>alert(2)</script>";
  serve({ "/jobs": { body: { items: [job({ name })] } } });
  show(<Jobs />);
  expect(await screen.findByText(name)).toBeTruthy();
  expect(document.querySelector("img, script")).toBeNull();
});

test("jobs are filtered by the server and loaded page by page", async () => {
  const calls = serve({
    "/jobs": ({ path }) =>
      path.includes("cursor=next")
        ? { body: { items: [job({ name: "second" })] } }
        : { body: { items: [job({ name: "first" })], next_cursor: "next" } },
  });
  show(<Jobs />, "/?state=FAILED");
  await user.click(await screen.findByRole("button", { name: "Load more" }));
  expect(await screen.findByText("second")).toBeTruthy();
  expect(screen.getByText("first")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
  expect(calls.every((x) => x.path.includes("state=FAILED"))).toBe(true);
});

test.each([
  [403, "NOT_PERMITTED", "You cannot see the jobs"],
  [400, "ORGANIZATION_REQUIRED", "Choose an organization"],
  [404, "NOT_FOUND", "The jobs could not be loaded"],
])("a refusal with %i %s is explained", async (status, code, title) => {
  serve({ "/jobs": refused(status, code) });
  show(<Jobs />);
  expect(await screen.findByRole("heading", { name: title })).toBeTruthy();
});

test("a wrong password is explained and the form can be used again", async () => {
  serve({ "/auth/login": refused(401, "INVALID_CREDENTIALS") });
  show(<Login />);
  await user.type(screen.getByLabelText("Email address"), "ada@example.test");
  await user.type(screen.getByLabelText("Password"), "wrong{Enter}");
  expect((await screen.findByRole("alert")).textContent).toContain("password is wrong");
  expect(screen.getByRole("button", { name: "Log in" }).getAttribute("aria-disabled")).toBeNull();
});

test("a new password must be typed twice, and the server's objection stands at its field", async () => {
  const errors = [{ field: "new_password", code: "X", message: "Do not use your email address" }];
  const calls = serve({ "/me/password": refused(422, "VALIDATION_FAILED", { errors }) });
  show(<NewPassword email="ada@example.test" />);
  await user.type(screen.getByLabelText("Temporary password"), "temporary");
  await user.type(screen.getByLabelText("New password"), "correct horse battery");
  await user.type(screen.getByLabelText("New password again"), "correct horse{Enter}");
  expect(await screen.findByText(/not the same/)).toBeTruthy();
  expect(calls).toHaveLength(0);
  await user.type(screen.getByLabelText("New password again"), " battery{Enter}");
  const message = await screen.findByText("Do not use your email address");
  expect(screen.getByLabelText("New password").getAttribute("aria-describedby")).toContain(message.id);
});
