import { createServer, request } from "node:http";
import { AxeBuilder } from "@axe-core/playwright";
import { expect, test, type BrowserContext, type Page, type WebSocketRoute } from "@playwright/test";

const value = (name: string) => {
  const found = process.env[name];
  if (!found) throw new Error(`${name} is missing`);
  return found;
};
const ENGINEER = "engineer@aurora.example";
const ADMIN = "admin@nexus.example";
const NEW_PASSWORD = "browser test horse battery";
const SCRIPT = `<img src=x onerror="document.title='hacked'"><script>document.title='hacked'</script>`;

let engineer: BrowserContext;
let page: Page;
const strange: string[] = [];

/** Whatever the content policy blocks, or fails in the program, is an error in the console of the browser. */
function watch(context: BrowserContext) {
  context.on("console", (message) => {
    // A reload also ends the live connection. That it works has a test of its own.
    const answer = /^(Failed to load resource|WebSocket connection to \S+ failed)/.test(message.text());
    if (message.type() === "error" && !answer) strange.push(message.text());
  });
  context.on("weberror", (error) => strange.push(String(error.error())));
}

async function logIn(on: Page, email: string, password: string) {
  await on.getByLabel("Email address").fill(email);
  await on.keyboard.press("Tab");
  await on.keyboard.type(password);
  await on.keyboard.press("Enter");
}

async function accessible(on: Page) {
  for (const colorScheme of ["light", "dark"] as const) {
    await on.emulateMedia({ colorScheme, reducedMotion: "reduce" });
    const { violations } = await new AxeBuilder({ page: on }).analyze();
    expect(violations.map((x) => [colorScheme, x.id, x.nodes.map((n) => n.html)])).toEqual([]);
  }
}

test.describe.configure({ mode: "serial" });
test.beforeAll(async ({ browser }) => {
  engineer = await browser.newContext();
  watch(engineer);
  page = await engineer.newPage();
});
test.afterAll(() => engineer.close());

test("the first login leads over an own password to the wanted page", async () => {
  await page.goto("/jobs?type=BATCH");
  await expect(page.getByRole("heading", { name: "Log in" })).toBeVisible();
  await accessible(page);
  await logIn(page, ENGINEER, "a wrong password");
  await expect(page.getByRole("alert")).toContainText("password is wrong");
  await page.getByLabel("Password").fill("");
  await logIn(page, ENGINEER, value("ENGINEER_PASSWORD"));
  await expect(page.getByRole("heading", { name: "Choose your own password" })).toBeVisible();
  await accessible(page);
  await page.getByLabel("Temporary password").fill(value("ENGINEER_PASSWORD"));
  await page.getByLabel("New password", { exact: true }).fill(NEW_PASSWORD);
  await page.getByLabel("New password again").fill(NEW_PASSWORD);
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { name: "Jobs" })).toBeVisible();
  expect(new URL(page.url()).search).toBe("?type=BATCH");
});

test("TC-SEC-16: a script in the name of a job is text", async () => {
  await expect(page.getByRole("rowheader", { name: SCRIPT })).toBeVisible();
  await expect(page).toHaveTitle("Jobs · NEXUS");
  await accessible(page);
  // Even code that gets into the page does not run.
  await page.evaluate(() => {
    const script = document.createElement("script");
    script.textContent = "document.title = 'hacked'";
    document.body.append(script);
  });
  await expect(page).toHaveTitle("Jobs · NEXUS");
  await expect.poll(() => strange.splice(0).join()).toContain("Content Security Policy");
});

test("jobs show their state and its reason", async () => {
  await page.getByLabel("Type").selectOption("");
  const row = page.getByRole("row", { name: /image-classifier/ });
  await expect(row).toContainText("Queued");
  await expect(row).toContainText("The job is valid and waits for a free place");
});

test("the GPUs of the cluster are shown, and the simulated ones are marked", async () => {
  await page.getByRole("link", { name: "GPU Explorer" }).click();
  await expect(page.getByRole("heading", { name: "reference-20" })).toBeAttached();
  await expect(page.getByText("Simulated", { exact: true })).toHaveCount(20);
  await expect(page.getByText("Sim", { exact: true })).toHaveCount(80);
  await accessible(page);
});

test("TC-E2E-03: every page with resources marks the simulated ones", async () => {
  const main = page.getByRole("main");
  await page.getByRole("link", { name: "Overview" }).click();
  await expect(main.getByText(/(All|[1-9]\d*% of the) nodes are simulated$/)).toBeVisible();
  await accessible(page);
  await page.getByRole("link", { name: "Nodes", exact: true }).click();
  await expect(page.getByRole("rowheader", { name: /Simulated$/ })).toHaveCount(20);
  await accessible(page);
  await page.getByRole("link", { name: "reference-07" }).click();
  await expect(page.getByRole("heading", { name: "reference-07" })).toBeVisible();
  await expect(main.getByText("Simulated", { exact: true })).toHaveCount(1);
  await expect(main.getByText("Sim", { exact: true })).toHaveCount(4);
  await accessible(page);
});

/** Submits a job over the API, as somebody else would. */
async function colleague(context: BrowserContext) {
  const post = async (path: string, data: object, headers = {}) => {
    const answer = await context.request.post(`/api/v1${path}`, { data, headers });
    expect(answer.ok(), await answer.text()).toBe(true);
    return (await answer.json()) as Record<string, string>;
  };
  const login = await post("/auth/login", { email: ADMIN, password: value("ADMIN_PASSWORD") });
  const headers = { Authorization: `Bearer ${login.access_token}` };
  const list = async (path: string, more = {}) => {
    const answer = await context.request.get(`/api/v1${path}`, { headers: { ...headers, ...more } });
    return ((await answer.json()) as { items: { id: string; name: string }[] }).items;
  };
  const org = (await list("/organizations")).find((x) => x.name === "Aurora Research")?.id ?? "";
  const team = (await list("/teams", { "X-Org-Id": org })).find((x) => x.name === "vision")?.id;
  return (name: string) =>
    post(
      "/jobs",
      {
        name,
        type: "BATCH",
        team_id: team,
        resources: { cpu: 1, memory: "1Gi" },
        execution: { image: "x:1", command: ["x"] },
      },
      { ...headers, "X-Org-Id": org, "Idempotency-Key": name.replace(" ", "-") },
    );
}

test("TC-INT-08: a change shows by itself, and none is missed after a loss of the connection", async ({
  browser,
}) => {
  test.setTimeout(60_000);
  const other = await browser.newContext();
  const submit = await colleague(other);
  const run = String(Date.now());
  const tab = await engineer.newPage();
  const connections: WebSocketRoute[] = [];
  let open = true;
  await tab.routeWebSocket(/\/api\/v1\/ws\?/, (socket) => {
    if (!open) return void socket.close();
    socket.connectToServer();
    connections.push(socket);
  });
  await tab.goto("/jobs");
  await expect(tab.getByRole("table")).toBeVisible();
  await expect.poll(() => connections.length).toBe(1);
  // Without a hint, the page would ask only once a minute.
  await submit(`first ${run}`);
  await expect(tab.getByRole("row", { name: `first ${run}` })).toContainText("Queued");

  open = false;
  await connections[0]?.close();
  await submit(`second ${run}`);
  await expect(tab.getByText("Live updates paused")).toBeVisible({ timeout: 15_000 });
  await expect(tab.getByRole("row", { name: `second ${run}` })).toContainText("Queued");
  await accessible(tab);

  open = true;
  await submit(`third ${run}`);
  await tab.evaluate(() => window.dispatchEvent(new Event("online")));
  await expect(tab.getByText("Live updates paused")).toBeHidden();
  await expect(tab.getByRole("row", { name: `third ${run}` })).toContainText("Queued");
  await submit(`fourth ${run}`);
  await expect(tab.getByRole("row", { name: `fourth ${run}` })).toContainText("Queued");
  await Promise.all([tab.close(), other.close()]);
});

/** Fast files and a slow API: only its answers take longer. */
async function slowly(delay: number, work: (address: string) => Promise<void>) {
  const server = createServer((incoming, outgoing) => {
    const { method, headers, url: path } = incoming;
    const forward = request({ host: "127.0.0.1", port: 8080, method, headers, path }, (answer) => {
      setTimeout(
        () => {
          outgoing.writeHead(answer.statusCode ?? 500, answer.headers);
          answer.pipe(outgoing);
        },
        path?.startsWith("/api/") ? delay : 0,
      );
    });
    incoming.pipe(forward);
  });
  await new Promise<void>((ready) => server.listen(8081, ready));
  try {
    await work("http://localhost:8081"); // cookies are the same for all ports
  } finally {
    server.closeAllConnections();
    server.close();
  }
}

test("a page that is reloaded again and again stays logged in", async () => {
  await slowly(300, async (address) => {
    const tab = await engineer.newPage();
    await tab.goto(`${address}/gpus`);
    for (let round = 0; round < 4; round++) {
      const renewal = tab.waitForRequest("**/auth/refresh");
      void tab.reload().catch(() => undefined); // the next reload interrupts it
      await renewal;
      await tab.waitForTimeout(50); // the server has the request, the browser no answer yet
    }
    await tab.reload();
    await expect(tab.getByRole("heading", { name: "GPU Explorer" })).toBeVisible();
    await tab.close();
  });
});

test("tabs share the login, and a logout ends all of them", async () => {
  const others = await Promise.all([engineer.newPage(), engineer.newPage(), engineer.newPage()]);
  await Promise.all(others.map((tab) => tab.goto("/jobs")));
  for (const tab of others) await expect(tab.getByRole("table")).toBeVisible();
  await page.getByRole("button", { name: "Log out" }).click();
  for (const tab of [page, ...others])
    await expect(tab.getByRole("heading", { name: "Log in" })).toBeVisible();
  await page.reload();
  await expect(page.getByRole("heading", { name: "Log in" })).toBeVisible();
});

test("a Super Admin chooses the organization", async ({ browser }) => {
  const context = await browser.newContext();
  watch(context);
  const admin = await context.newPage();
  await admin.goto("/jobs");
  await logIn(admin, ADMIN, value("ADMIN_PASSWORD"));
  await expect(admin.getByRole("heading", { name: "Choose an organization" })).toBeVisible();
  await admin.getByLabel("Organization").selectOption("Aurora Research");
  await expect(admin.getByRole("row", { name: /image-classifier/ })).toBeVisible();
  await admin.getByLabel("Organization").selectOption("Borealis Robotics");
  await expect(admin.getByRole("heading", { name: "No job has been submitted yet" })).toBeVisible();
  await admin.reload();
  await expect(admin.getByRole("heading", { name: "No job has been submitted yet" })).toBeVisible();

  // TC-SEC-16: a browser sends the login only from this site, and shows another site no answer.
  const [cookie, ...more] = await context.cookies("http://localhost:8080/api/v1/auth/refresh");
  expect(more).toEqual([]);
  expect(cookie).toMatchObject({ httpOnly: true, secure: true, sameSite: "Strict", path: "/api/v1/auth" });
  for (const method of ["GET", "OPTIONS"]) {
    const headers = { Origin: "https://foreign.example", "Access-Control-Request-Method": "GET" };
    const answer = await context.request.fetch("/api/v1/jobs", { method, headers });
    expect(answer.ok()).toBe(false);
    expect(answer.headers()).not.toHaveProperty("access-control-allow-origin");
  }
  await context.close();
});

test("TC-E2E-02: from the invitation to a job, by form and by YAML", async ({ browser }) => {
  const [office, home] = await Promise.all([browser.newContext(), browser.newContext()]);
  watch(office);
  watch(home);
  const admin = await office.newPage();
  await admin.goto("/users");
  await logIn(admin, ADMIN, value("ADMIN_PASSWORD"));
  await admin.getByLabel("Organization", { exact: true }).selectOption("Aurora Research");
  await expect(admin.getByRole("region", { name: "Members" })).toBeVisible();
  await accessible(admin);
  const run = String(Date.now()); // also a second run in the same database finds only its own things
  const [email, first, second] = [`ada.${run}@example.test`, `form ${run}`, `yaml ${run}`];
  const invite = admin.getByRole("button", { name: "Invite somebody" });
  await invite.click();
  await admin.keyboard.press("Escape");
  await expect(admin.getByRole("dialog")).toBeHidden();
  await expect(invite).toBeFocused();
  await admin.keyboard.press("Enter");
  await admin.getByLabel("Email address", { exact: true }).fill(email);
  await admin.getByLabel("For", { exact: true }).selectOption("Team vision");
  await admin.getByLabel("Role", { exact: true }).selectOption("ML Engineer");
  await accessible(admin);
  await admin.keyboard.press("Tab");
  await admin.getByRole("button", { name: "Create invitation" }).click();
  const link = (await admin.getByText("/join#").textContent()) ?? "";
  await admin.getByRole("button", { name: "Done" }).click();
  await expect(admin.getByRole("row", { name: new RegExp(email) })).toContainText(/[67] days/);
  await admin.getByRole("button", { name: `Withdraw the invitation of ${email}` }).click();
  await admin.keyboard.press("Escape");
  for (const name of ["Organizations", "Settings"]) {
    await admin.getByRole("link", { name }).click();
    await expect(admin.getByRole("heading", { name, level: 1 })).toBeVisible();
    await expect(admin.getByRole("table").first()).toBeVisible();
    await accessible(admin);
  }

  const ada = await home.newPage();
  const asked: string[] = [];
  ada.on("request", (request) => asked.push(request.url()));
  await ada.goto(link);
  await ada.getByRole("button", { name: "I have no account yet" }).click();
  await accessible(ada);
  await ada.getByLabel("Your name", { exact: true }).fill("Ada");
  await ada.getByLabel("Email address", { exact: true }).fill(email);
  await ada.getByLabel("Password", { exact: true }).fill(NEW_PASSWORD);
  await ada.keyboard.press("Enter");
  await ada.getByRole("button", { name: "Accept the invitation" }).click();
  await expect(ada.getByRole("heading", { name: "Overview" })).toBeVisible();
  const token = link.split("#")[1] ?? "";
  expect(token.length).toBeGreaterThan(20);
  expect(asked.filter((address) => new URL(address).search.includes(token))).toEqual([]);
  expect(ada.url()).not.toContain(token);

  await ada.getByRole("link", { name: "Jobs" }).click();
  await ada.getByRole("link", { name: "Submit a job" }).click();
  await ada.getByRole("button", { name: "Submit job" }).click();
  await expect(ada.getByLabel("Name", { exact: true })).toHaveAttribute("aria-invalid", "true");
  await accessible(ada);
  await ada.getByLabel("Name", { exact: true }).fill(first);
  await ada.getByLabel("Image", { exact: true }).fill("registry.example/vision/train:1");
  await expect(ada.getByText("Fits now")).toBeVisible();
  await ada.getByRole("button", { name: "Submit job" }).click();
  await expect(ada.getByRole("heading", { name: first })).toBeVisible();
  await expect(ada.getByText(/waits for a free place/)).toBeVisible();
  await accessible(ada);

  await ada.getByRole("link", { name: "Submit again with changes" }).click();
  await ada.getByRole("button", { name: "YAML" }).click();
  const text = await ada.getByLabel("Specification", { exact: true }).inputValue();
  await ada
    .getByLabel("Specification", { exact: true })
    .fill(text.replace(first, second) + "# from the keyboard\n");
  await accessible(ada);
  await ada.getByRole("button", { name: "Submit job" }).click();
  await expect(ada.getByRole("heading", { name: second })).toBeVisible();
  await ada.getByRole("link", { name: "Jobs" }).last().click();
  for (const name of [first, second])
    await expect(ada.getByRole("row", { name: new RegExp(name) })).toContainText("Queued");
  await Promise.all([office.close(), home.close()]);
});

test.afterEach(() => {
  expect(strange).toEqual([]);
});
