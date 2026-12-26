import { defineConfig } from "@playwright/test";

/** Against the running platform. scripts/smoke.py starts it, in the network of the console container. */
export default defineConfig({
  testDir: "e2e",
  outputDir: "/tmp/test-results",
  reporter: [["line"]],
  workers: 1,
  timeout: 30_000,
  expect: { timeout: 10_000 },
  // localhost, because browsers keep a Secure cookie without TLS only there
  use: {
    baseURL: process.env.CONSOLE_URL ?? "http://localhost:8080",
    viewport: { width: 1440, height: 900 },
  },
});
