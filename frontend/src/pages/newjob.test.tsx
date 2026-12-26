import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test } from "vitest";
import { parse } from "yaml";
import { session } from "../api/session";
import { ada, pathNow, show } from "../test-page";
import { granted, refused, serve, type Call } from "../test-server";
import { NewJob } from "./newjob";

const user = userEvent.setup();
const TEAMS = {
  body: {
    items: [
      { id: "t1", name: "vision" },
      { id: "t2", name: "language" },
    ],
  },
};
const QUEUES = {
  body: {
    items: [
      { id: "q1", name: "night", team_id: "t1" },
      { id: "q2", name: "other", team_id: "t2" },
    ],
  },
};
const fine = { valid: true, errors: [], warnings: [], fit: "NOW", quota_remaining: {} };
const base = { "/teams": TEAMS, "/queues": QUEUES, "/nodes": { body: { items: [] } } };
const engineer = ada("ML_ENGINEER", "t1");
const sent = (calls: Call[], path: string) => calls.filter((x) => x.path === path);
const open = (address = "/jobs/new", me = engineer) => show(<NewJob />, address, me, "/jobs/new");

beforeEach(async () => {
  serve({ "/auth/refresh": granted() });
  await session.renew();
});

test("the form and the YAML are the same specification, and the server gets exactly this text", async () => {
  const calls = serve({
    ...base,
    "/jobs/validate": { body: fine },
    "/jobs": { status: 202, body: { id: "j9", state: "SUBMITTED" } },
  });
  open();
  await user.type(await screen.findByLabelText("Name"), "night run");
  const cpu = screen.getByLabelText("CPU cores");
  await user.clear(cpu);
  await user.type(cpu, "0.5");
  await user.selectOptions(screen.getByLabelText("Priority"), "HIGH");
  await user.selectOptions(await screen.findByLabelText("Queue"), "night");
  expect(within(screen.getByLabelText("Queue")).queryByText("other")).toBeNull(); // of another team
  const command = screen.getByLabelText("Command");
  await user.clear(command);
  await user.type(command, "python{Enter}my file.py{Enter}");
  await user.click(screen.getByRole("button", { name: "YAML" }));
  const area = screen.getByLabelText<HTMLTextAreaElement>("Specification");
  expect(parse(area.value)).toMatchObject({
    name: "night run",
    team_id: "t1",
    queue: "night",
    resources: { cpu: 0.5 },
    scheduling: { priority: "HIGH" },
    execution: { command: ["python", "my file.py"] },
  });
  await user.type(area, "# by hand");
  await user.click(screen.getByRole("button", { name: "Form" }));
  expect(screen.getByLabelText<HTMLInputElement>("CPU cores").value).toBe("0.5");
  await user.click(screen.getByRole("button", { name: "Submit job" }));
  await waitFor(() => expect(pathNow()).toBe("/jobs/j9"));
  const [post] = sent(calls, "/jobs");
  expect(post?.headers.get("content-type")).toBe("application/yaml");
  expect(post?.body).toBe(area.value);
  expect(post?.body).toContain("# by hand");
});

test("a second try after a lost answer has the same key, and a changed job another one", async () => {
  const calls = serve({
    ...base,
    "/jobs/validate": { body: fine },
    "/jobs": [refused(503, "NOT_READY"), refused(503, "NOT_READY"), refused(503, "NOT_READY")],
  });
  open();
  const submit = await screen.findByRole("button", { name: "Submit job" });
  for (const count of [1, 2]) {
    await user.click(submit);
    await waitFor(() => expect(sent(calls, "/jobs")).toHaveLength(count));
    expect(await screen.findByRole("alert")).toBeTruthy();
  }
  await user.type(screen.getByLabelText("Name"), "x");
  await user.click(submit);
  await waitFor(() => expect(sent(calls, "/jobs")).toHaveLength(3));
  const [first, second, third] = sent(calls, "/jobs").map((x) => x.headers.get("idempotency-key"));
  expect(first).toHaveLength(36);
  expect(second).toBe(first);
  expect(third).not.toBe(first);
});

test("a problem stands at its field once the field was used, and at all fields after a try", async () => {
  const errors = [
    { field: "name", code: "X", message: "give a name" },
    { field: "execution.command.0", code: "X", message: "no program" },
    { field: "resources.memory", code: "X", message: "too much" },
  ];
  serve({
    ...base,
    "/jobs/validate": { body: { ...fine, valid: false, errors, fit: "NEVER" } },
    "/jobs": refused(422, "VALIDATION_FAILED", { errors }),
  });
  open();
  const check = within(await screen.findByRole("complementary", { name: "Check" }));
  expect(await check.findByText("Still to correct")).toBeTruthy();
  expect(check.queryByText("Never fits")).toBeNull(); // it was not examined
  const at = (label: string) => screen.getByLabelText(label).getAttribute("aria-invalid");
  expect([at("Name"), at("Memory"), at("Command")]).toEqual([null, null, null]);
  await user.type(screen.getByLabelText("Memory"), "0");
  await waitFor(() => expect(at("Memory")).toBe("true"));
  expect(at("Name")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Submit job" }));
  await waitFor(() => expect([at("Name"), at("Command")]).toEqual(["true", "true"]));
  expect(screen.getByRole("alert").textContent).toContain("give a name");
  expect(pathNow()).toBe("/jobs/new");
});

test.each([
  [{ ...fine, fit: "LATER" }, "Fits later"],
  [fine, "Fits now"],
  [
    {
      ...fine,
      valid: false,
      fit: "NEVER",
      errors: [{ field: "resources", code: "UNSATISFIABLE", message: "m" }],
    },
    "Never fits",
  ],
])("the server's judgement is shown: %#", async (body, text) => {
  serve({ ...base, "/jobs/validate": { body } });
  open();
  expect(await screen.findByText(text)).toBeTruthy();
});

test("YAML with a mistake is not lost, and the place of the mistake is told", async () => {
  serve({
    ...base,
    "/jobs/validate": refused(400, "MALFORMED_REQUEST", { detail: "The YAML is not valid in line 1" }),
  });
  open("/jobs/new?view=yaml");
  const area = await screen.findByLabelText<HTMLTextAreaElement>("Specification");
  await user.clear(area);
  await user.type(area, "name: [[");
  expect(await screen.findByText("The YAML is not valid in line 1.")).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Form" }));
  expect(screen.getByText("The form cannot show this text")).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Back to the YAML" }));
  expect(screen.getByLabelText<HTMLTextAreaElement>("Specification").value).toBe("name: [");
});

test("an earlier job is the start of a new one", async () => {
  const spec = {
    name: "old",
    type: "BATCH",
    team_id: "t1",
    queue: "default",
    resources: { cpu: 2, memory: "1Gi", gpu: 1, gpu_type: ["A100", "T4"] },
    execution: { image: "x:1", command: ["run"], framework: "none" },
    distributed: { nodes: 1, strategy: "SINGLE" },
    scheduling: { priority: "NORMAL" },
  };
  serve({
    ...base,
    "/jobs/validate": { body: fine },
    "/jobs/j1": { body: { id: "j1", state: "FAILED", spec } },
  });
  open("/jobs/new?from=j1");
  expect((await screen.findByLabelText<HTMLInputElement>("Name")).value).toBe("old");
  const chosen = (label: string) => screen.getByLabelText<HTMLSelectElement>(label).selectedOptions[0]?.text;
  expect(["Queue", "Priority", "Strategy", "Framework", "GPU model"].map(chosen)).toEqual([
    "Default queue of the team",
    "Normal",
    "Single process",
    "None",
    "A100 or T4",
  ]);
});

test("with several teams one must be chosen, and without a fitting role there is no form", async () => {
  serve({ ...base, "/jobs/validate": { body: fine } });
  const { unmount } = open("/jobs/new", ada("ORG_ADMIN"));
  const team = await screen.findByLabelText<HTMLSelectElement>("Team");
  expect([...team.options].map((x) => x.text)).toEqual(["Choose a team", "vision", "language"]);
  unmount();
  open("/jobs/new", ada("VIEWER", "t1"));
  expect(await screen.findByText("You cannot submit jobs here")).toBeTruthy();
});
