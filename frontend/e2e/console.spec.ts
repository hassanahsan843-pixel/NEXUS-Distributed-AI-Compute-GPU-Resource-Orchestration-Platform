import { createServer, request } from "node:http";
import { AxeBuilder } from "@axe-core/playwright";
import { expect, test, type BrowserContext, type Page } from "@playwright/test";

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
    const answer = message.text().startsWith("Failed to load resource");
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

test.afterEach(() => {
  expect(strange).toEqual([]);
});
