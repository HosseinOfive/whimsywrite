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

// E2E_BASE_URL points the suite at an ALREADY-RUNNING server instead of starting
// its own -- used to run the identical tests against the containerised `web`
// (Phase 9 step 1), which is the artefact production actually deploys. Without
// it nothing would ever exercise the image: the suite's own `next start` shares
// the source but not the Dockerfile, the standalone output, the copied
// .next/static, HOSTNAME, or the non-root user.
const EXTERNAL_BASE_URL = process.env.E2E_BASE_URL;
const BASE_URL = EXTERNAL_BASE_URL ?? `http://127.0.0.1:${PORT}`;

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
    // Only for an EXTERNAL https target, which in practice means the Phase 9
    // step 3 rehearsal: Caddy serving `localhost` with a certificate from its
    // own internal CA, which no browser trusts and no public CA would issue.
    //
    // Gated on the URL's scheme as well as on E2E_BASE_URL being set, so the
    // relaxation cannot reach the two targets that must never have it: the
    // suite's own `next start` on 3100, and the containerised web on 3002.
    // Both are plain http, and a config that ignored certificate errors
    // everywhere would also ignore a real one against the real domain.
    ignoreHTTPSErrors: EXTERNAL_BASE_URL?.startsWith("https://") ?? false,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },

  projects: [
    {
      name: "e2e",
      use: { ...devices["Desktop Chrome"] },
      testIgnore: /(live|cap)\.spec\.ts/,
    },
    {
      name: "live",
      use: { ...devices["Desktop Chrome"] },
      testMatch: /live\.spec\.ts/,
    },
    // The spend-cap spec, LAST and alone.
    //
    // It writes a global, site-wide counter in Redis, so while it is at the cap
    // every turn in every other spec would be refused. `dependencies` makes
    // "after the rest" a declared constraint rather than a consequence of
    // alphabetical order -- cap.spec.ts would otherwise sort first and break
    // everything behind it. workers:1 and fullyParallel:false already prevent
    // overlap; this prevents precedence.
    {
      name: "caps",
      use: { ...devices["Desktop Chrome"] },
      testMatch: /cap\.spec\.ts/,
      dependencies: ["e2e"],
    },
  ],

  // Omitted entirely when E2E_BASE_URL is set: Playwright must not start, wait
  // for, or shut down a server it does not own.
  webServer: EXTERNAL_BASE_URL
    ? undefined
    : {
        command: `npm run start -- -p ${PORT}`,
        url: BASE_URL,
        reuseExistingServer: !process.env.CI,
        timeout: 120_000,
      },
});
