import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test } from "vitest";
import type { Job, Node } from "../api/queries";
import { session } from "../api/session";
import { ada, membership, show } from "../test-page";
import { granted, refused, serve } from "../test-server";
import { JobDetail, actorOf, durationOf } from "./job";
import { NodeDetail } from "./node";
import { ageOf, hardwareOf, Nodes } from "./nodes";
import { Overview } from "./overview";

const user = userEvent.setup();
const GiB = 2 ** 30;

beforeEach(async () => {
  serve({ "/auth/refresh": granted() });
  await session.renew();
});

const capacity = { total: 10_000, allocatable: 8000, allocated: 2000 };
const metrics = {
  nodes_by_state: { READY: 3, LOST: 1 },
  cpu_millis: capacity,
  memory_bytes: { total: 0, allocatable: 0, allocated: 0 },
  gpus: { total: 9, allocatable: 7, allocated: 2 },
  gpus_measured: 6,
  gpu_utilization_pct: 41.6,
  jobs_by_state: { RUNNING: 2, FAILED: 1 },
  simulated_share: 0.25,
  as_of: "2026-12-26T10:00:00Z",
};
const queue = { id: "q", name: "night", team_id: "t1", paused: true, depth: 4, oldest_wait_seconds: 130 };
const around = {
  "/queues": {
    body: {
      items: [
        queue,
        { ...queue, id: "r", name: "all", team_id: null, paused: false, depth: 0, oldest_wait_seconds: null },
      ],
    },
  },
  "/teams": { body: { items: [{ id: "t1", name: "vision" }] } },
};

test("the overview keeps capacity, allocated and utilized apart", async () => {
  serve({ ...around, "/metrics/cluster": { body: metrics } });
  show(<Overview />);
  const figure = async (name: string) => (await screen.findByText(name)).closest("div")?.textContent;
  expect(await figure("Capacity")).toBe("Capacity9GPUs, 7 ready for jobs");
  expect(await figure("Allocated")).toBe("Allocated2reserved for jobs");
  expect(await figure("Utilized")).toBe("Utilized42%mean of 6 GPUs that report");
  expect(screen.getByText("25% of the nodes are simulated")).toBeTruthy();
  expect(screen.getByText("2 / 8 cores")).toBeTruthy();
  const link = (name: RegExp) => screen.getByRole("link", { name }).getAttribute("href");
  expect([link(/Lost/), link(/Running/)]).toEqual(["/nodes?state=LOST", "/jobs?state=RUNNING"]);
  const night = within(await screen.findByRole("row", { name: /night/ }));
  expect([night.getByText("Paused"), night.getByText("vision"), night.getByText("4 jobs")]).toHaveLength(3);
  expect(night.getByText("2 min")).toBeTruthy();
  expect(within(screen.getByRole("row", { name: /all/ })).getByText("Whole organization")).toBeTruthy();
});

test("what nobody measures is not shown as zero on the overview", async () => {
  const unknown = { gpu_utilization_pct: undefined };
  serve({
    ...around,
    "/metrics/cluster": { body: { ...metrics, ...unknown, gpus_measured: 0, simulated_share: 0 } },
  });
  show(<Overview />);
  expect(await screen.findByText("no GPU reports it")).toBeTruthy();
  expect(screen.queryByText("0%")).toBeNull();
  expect(screen.queryByText(/simulated/i)).toBeNull();
});

const gpu = (more = {}) => ({
  id: Math.random().toString(),
  index: 0,
  model: "A100",
  uuid: "GPU-1",
  memory_total_bytes: 80 * GiB,
  health: "HEALTHY",
  allocated: false,
  simulated: false,
  ...more,
});
const node = (more = {}) =>
  ({
    id: "n1",
    pool_id: "p1",
    hostname: "alpha",
    state: "READY",
    cordoned: false,
    simulated: false,
    labels: { rack: "a" },
    cpu_millis: capacity,
    memory_bytes: { total: 16 * GiB, allocatable: 14 * GiB, allocated: 0 },
    network: [{ name: "eth0", speed_mbps: 0 }],
    gpus: [gpu(), gpu({ index: 1, health: "UNHEALTHY" }), gpu({ index: 2, model: "T4" })],
    heartbeat_age_seconds: 4,
    ...more,
  }) as unknown as Node;
const POOLS = { body: { items: [{ id: "p1", name: "local" }] } };

test("hardware and age of a node", () => {
  expect(hardwareOf(node())).toBe("2 × A100, 1 × T4");
  expect(hardwareOf(node({ gpus: [] }))).toBe("No GPU");
  expect(ageOf(node(), 30_000)).toBe("34 s ago"); // it goes on since the answer
  expect(ageOf(node(), -5)).toBe("4 s ago");
  expect(ageOf(node({ heartbeat_age_seconds: undefined }), 0)).toBe("Never");
});

test("nodes: filter in the address, simulated ones are marked", async () => {
  const items = [node(), node({ id: "n2", hostname: "beta", simulated: true, state: "LOST" })];
  serve({ "/nodes": { body: { items } }, "/node-pools": POOLS });
  show(<Nodes />);
  expect(within(await screen.findByRole("row", { name: /beta/ })).getByText("Simulated")).toBeTruthy();
  const alpha = within(screen.getByRole("row", { name: /alpha/ }));
  expect(alpha.queryByText("Simulated")).toBeNull();
  expect(alpha.getByText("1 not healthy")).toBeTruthy();
  await user.selectOptions(screen.getByLabelText("Hardware"), "real");
  expect(screen.queryByRole("row", { name: /beta/ })).toBeNull();
  await user.selectOptions(screen.getByLabelText("State"), "LOST");
  expect(screen.getByText("No node matches the filter")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Connect a node" })).toBeNull(); // only for a Super Admin
});

test("a Super Admin gets a token, and a failed one does not create the pool twice", async () => {
  const calls = serve({
    "/nodes": { body: { items: [node()] } },
    "/node-pools": ({ method }) =>
      method === "POST" ? { status: 201, body: { id: "p2", name: "new" } } : POOLS,
    "/node-pools/p2/bootstrap-tokens": [
      refused(503, "NOT_READY"),
      { status: 201, body: { token: "nxb_secret", expires_at: "2026-12-26T12:00:00Z" } },
    ],
  });
  show(<Nodes />, "/", ada("SUPER"));
  await screen.findByRole("row", { name: /alpha/ });
  await user.click(screen.getByRole("button", { name: "Connect a node" }));
  await user.selectOptions(screen.getByLabelText("Node pool"), "New pool…");
  await user.type(screen.getByLabelText("Name of the pool"), "new");
  await user.click(screen.getByRole("button", { name: "Create token" }));
  expect(await screen.findByRole("alert")).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Create token" }));
  expect(await screen.findByText("nxb_secret")).toBeTruthy();
  const made = calls.filter((x) => x.method === "POST" && x.path === "/node-pools");
  expect(made.map((x) => x.body)).toEqual([{ name: "new", provider: "MANUAL" }]);
});

test("one node: missing values are named, and a lost one says that they are old", async () => {
  serve({ "/nodes/n1": { body: node({ state: "LOST", simulated: true }) }, "/node-pools": POOLS });
  show(<NodeDetail />, "/nodes/n1", ada("VIEWER"), "/nodes/:id");
  expect(await screen.findByRole("heading", { name: "alpha" })).toBeTruthy();
  expect(screen.getByText(/does not answer/)).toBeTruthy();
  expect(screen.getByText("Simulated")).toBeTruthy();
  const first = within(screen.getByRole("row", { name: /0: A100/ }));
  expect(first.getAllByText("Not available")).toHaveLength(4); // load, memory, temperature, power
  expect(screen.getByText("rack=a")).toBeTruthy();
});

const spec = {
  name: "train",
  type: "TRAINING",
  resources: { cpu: 8, memory: "32Gi", gpu: 2 },
  execution: { image: "x:1", command: ["run"] },
};
const job = (more = {}) =>
  ({
    id: "j1",
    name: "train",
    type: "TRAINING",
    state: "QUEUED",
    reason_text: "The job waits",
    queue_position: 2,
    queue_id: "q",
    team_id: "t1",
    submitted_by: "bob",
    spec,
    version: 3,
    submitted_at: new Date().toISOString(),
    ...more,
  }) as unknown as Job;
const event = (id: string, to_state: string, actor: string, reason?: string) => ({
  id,
  kind: "state_changed",
  to_state,
  actor,
  reason,
  created_at: new Date().toISOString(),
});

test("a job tells its reason, who submitted it, and its history with the newest first", async () => {
  serve({
    ...around,
    "/members": { body: { items: [membership("bob", "ML_ENGINEER", "t1")] } },
    "/jobs/j1": { body: job() },
    "/jobs/j1/events": {
      body: {
        items: [
          event("1", "SUBMITTED", "USER:bob", "WAITING_FOR_VALIDATION"),
          event("2", "QUEUED", "SYSTEM:job-validator"),
        ],
      },
    },
  });
  show(<JobDetail />, "/jobs/j1", ada("ML_ENGINEER", "t1"), "/jobs/:id");
  expect(await screen.findByText("The job waits. Position 2 in its queue")).toBeTruthy();
  const history = within(await screen.findByRole("region", { name: "History" }));
  const rows = history.getAllByRole("row").slice(1);
  expect(rows.map((x) => x.textContent.replace(/\d+ s ago/, ""))).toEqual([
    "Queued–NEXUS",
    "SubmittedWaiting for validationbob",
  ]);
  const again = screen.getByRole("link", { name: "Submit again with changes" });
  expect(again.getAttribute("href")).toBe("/jobs/new?from=j1");
  await user.click(screen.getByRole("button", { name: "Show the specification" }));
  expect(screen.getByRole("region", { name: "Specification" }).textContent).toContain("memory: 32Gi");
});

test("a job of another organization does not exist, and a viewer cannot submit it again", async () => {
  serve({ ...around, "/members": { body: { items: [] } }, "/jobs/j1": refused(404, "NOT_FOUND") });
  const { unmount } = show(<JobDetail />, "/jobs/j1", ada("VIEWER"), "/jobs/:id");
  expect(await screen.findByText("The job could not be loaded")).toBeTruthy();
  unmount();
  serve({
    ...around,
    "/members": { body: { items: [] } },
    "/jobs/j1": { body: job() },
    "/jobs/j1/events": { body: { items: [] } },
  });
  show(<JobDetail />, "/jobs/j1", ada("VIEWER"), "/jobs/:id");
  expect(await screen.findByText("Somebody who is not a member")).toBeTruthy();
  expect(screen.queryByRole("link", { name: "Submit again with changes" })).toBeNull();
});

test("actors and durations", () => {
  expect(actorOf("API_KEY:x", [])).toBe("An API key");
  const started_at = "2026-12-26T10:00:00Z";
  const now = Date.parse("2026-12-26T12:00:00Z");
  expect(durationOf(job(), now)).toBe("Not started");
  expect(durationOf(job({ started_at }), now)).toBe("2 h");
  expect(durationOf(job({ started_at, finished_at: "2026-12-26T10:05:00Z" }), now)).toBe("5 min");
});
