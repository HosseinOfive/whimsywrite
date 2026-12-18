import { defineConfig, devices } from "@playwright/test";

/**
 * Two projects, because the suite has two different costs.
 *
 *   npm run e2e        the default: FAKE_LLM stack, deterministic, free
 *   npm run e2e:live   one smoke test against real OpenAI, opt-in
 *
 * `live` is a separate project rather than a grep flag so there is no way to
 * run it by forgetting something. You have to name it.
 *
 * The web server is the PRODUCTION build, not `next dev`. That is deliberate:
 * `next start` serves the stream through gzip, and `no-transform` is the only
 * reason SSE survives it (CLAUDE.md, step 6). A suite that only ever exercised
 * the dev server could not catch a regression there.
 */
const PORT = 3100; // not 3001: a running dev server must not be disturbed by a test run
const BASE_URL = `http://127.0.0.1:${PORT}`;

export default defineConfig({
  testDir: "./e2e",
  // A turn takes ~5s through the real graph even when the model is faked, and a
  // story is four of them, so the default 30s is not enough for a whole story.
  timeout: 120_000,
  expect: { timeout: 15_000 },
  fullyParallel: false, // turns take a Redis lock per game; keep runs legible
  workers: 1,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : [["list"]],

  use: {
    baseURL: BASE_URL,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },

  projects: [
    {
      name: "e2e",
      use: { ...devices["Desktop Chrome"] },
      testIgnore: /live\.spec\.ts/,
    },
    {
      name: "live",
      use: { ...devices["Desktop Chrome"] },
      testMatch: /live\.spec\.ts/,
    },
  ],

  webServer: {
    command: `npm run start -- -p ${PORT}`,
    url: BASE_URL,
    reuseExistingServer: !process.env.CI,
    timeout: 120_000,
  },
});
