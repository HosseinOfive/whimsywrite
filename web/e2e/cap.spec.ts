import { execFileSync } from "node:child_process";
import { expect, test } from "@playwright/test";

import { formNote, freshUser, register, startStory, choices, segments } from "./fixtures";

/**
 * The daily turn cap, through the UI.
 *
 * This spec runs in its own Playwright project with `dependencies: ["e2e"]`, so
 * "after everything else" is declared rather than inherited from alphabetical
 * order. It has to be last: the counter it manipulates is GLOBAL and site-wide,
 * so a spec that set it to the cap and then failed before cleaning up would
 * refuse every turn in every spec that ran afterwards. Ordering is the
 * containment, and afterEach is the second layer.
 *
 * NO TEST-ONLY HTTP ROUTE. Anything that could set the counter over HTTP would
 * also exist in production, where it would be a way to turn the spend cap off.
 * The counter is written straight into Redis with redis-cli instead, which can
 * only be done by someone who already has the container.
 */

// ---------------------------------------------------------------------------
// Reading the live configuration rather than assuming it.
//
// An earlier manual probe set the counter to 50 "because production is 50" while
// the container was running the dev default of 10000. The cap did not fire, a
// real turn went through, and real money was spent proving nothing. So: ask the
// api container what its cap actually is, and build the key the same way the
// gateway's day_key() does. A hard-coded number here would be the same bug with
// a test runner in front of it.
// ---------------------------------------------------------------------------

function compose(args: string[]): string {
  return execFileSync(
    "docker",
    ["compose", "-f", "docker-compose.yml", "-f", "docker-compose.e2e.yml", ...args],
    { cwd: "..", encoding: "utf8", stdio: ["ignore", "pipe", "pipe"] },
  ).trim();
}

/** The gateway's own DAILY_TURN_CAP, read out of the running container. */
function liveCap(): number {
  const out = compose([
    "exec", "-T", "api", "python", "-I", "-c",
    'import sys; sys.path.insert(0, "/app")\nfrom gateway.config import settings\nprint(settings.DAILY_TURN_CAP)',
  ]);
  const cap = Number.parseInt(out, 10);
  if (!Number.isInteger(cap) || cap < 1) {
    throw new Error(
      `could not read DAILY_TURN_CAP from the api container (got ${JSON.stringify(out)})`,
    );
  }
  return cap;
}

/**
 * sf2:cap:daily_turns:<YYYY-MM-DD>, in UTC, exactly as spend_caps.day_key does.
 *
 * toISOString() is always UTC, so slicing the date off it cannot drift with the
 * runner's timezone -- which matters, because a key built in local time would
 * silently miss the real counter for several hours a day and the spec would
 * "pass" by refusing nothing.
 */
function todayKey(): string {
  return `sf2:cap:daily_turns:${new Date().toISOString().slice(0, 10)}`;
}

// Read once: it is the same container for the whole run, and shelling out for it
// on every redis() call would triple the spec's docker exec count for nothing.
let cachedPassword: string | null = null;

/**
 * The Redis password, taken from the gateway's own REDIS_URL.
 *
 * NOT from the redis container: compose interpolates REDIS_PASSWORD into its
 * `command` (redis-server --requirepass ...), so it is never in that container's
 * environment and `printenv` exits 1 there. Reading the URL the APPLICATION
 * authenticates with is better anyway -- the spec cannot drift from the running
 * Redis, because it is using the same credential the gateway is using.
 */
function redisPassword(): string {
  const url = compose(["exec", "-T", "api", "printenv", "REDIS_URL"]);
  // redis://:<password>@host:port/db
  const password = new URL(url).password;
  if (!password) {
    throw new Error(`no password in the gateway's REDIS_URL (${url.replace(/:[^:@]*@/, ":***@")})`);
  }
  return password;
}

function redis(args: string[]): string {
  cachedPassword ??= redisPassword();
  return compose([
    "exec", "-T", "redis", "redis-cli", "-a", cachedPassword, "--no-auth-warning", ...args,
  ]);
}

test.describe("daily turn cap", () => {
  test.describe.configure({ mode: "serial" });

  test.afterEach(() => {
    // In afterEach, not at the end of the test body: a failed assertion aborts
    // the body, and a counter left at the cap would refuse every turn for the
    // rest of the UTC day -- including the next run of the whole suite.
    redis(["DEL", todayKey()]);
  });

  test("a reader at the cap is told so, and the story is untouched", async ({ page }) => {
    const cap = liveCap();
    const user = freshUser();
    await register(page, user);

    // The story must exist BEFORE the cap is reached: this tests a reader who is
    // mid-story, which is the case where the message has to reassure them that
    // nothing was lost.
    const gameId = await startStory(page, "fantasy", "Cap spec");
    // page.request, not the standalone `request` fixture: this call has to be
    // made AS the signed-in reader, and only the page's context carries their
    // httpOnly cookie. The bare fixture is a separate context with no cookies,
    // so it gets a 401 and the assertion fails for a reason that has nothing to
    // do with caps.
    const before = await page.request.get(`/api/games/${gameId}`);
    expect(before.ok()).toBeTruthy();
    const turnsBefore = (await before.json()).turn_count;
    expect(turnsBefore).toBeGreaterThan(0);

    const segmentsBefore = await segments(page).count();

    redis(["SET", todayKey(), String(cap)]);
    expect(redis(["GET", todayKey()])).toBe(String(cap));

    // Commit a choice the ordinary way. 1 focuses the row, Enter commits.
    await page.keyboard.press("1");
    await page.keyboard.press("Enter");

    // Located by role and accessible name, like everything else in this suite.
    await expect(formNote(page)).toContainText(/Today's turns are all used/i);
    await expect(formNote(page)).toContainText(/story is saved/i);

    // The transcript survives, and no new segment was appended.
    expect(await segments(page).count()).toBe(segmentsBefore);

    // The choices stay READABLE but cannot be committed.
    await expect(choices(page).first()).toBeVisible();
    await expect(choices(page).first()).toBeDisabled();

    // The server agrees: nothing was written.
    const after = await page.request.get(`/api/games/${gameId}`);
    expect((await after.json()).turn_count).toBe(turnsBefore);
  });

  test("with headroom restored, the same story continues", async ({ page }) => {
    // The mirror image, and the part that proves the refusal released the lock:
    // if it had not, this turn would get a 409 instead of a segment.
    const cap = liveCap();
    const user = freshUser();
    await register(page, user);
    const gameId = await startStory(page, "fantasy", "Cap recovery spec");
    const turnsBefore = (await (await page.request.get(`/api/games/${gameId}`)).json()).turn_count;

    redis(["SET", todayKey(), String(cap)]);
    await page.keyboard.press("1");
    await page.keyboard.press("Enter");
    await expect(formNote(page)).toContainText(/Today's turns are all used/i);

    redis(["DEL", todayKey()]);
    await page.reload();                       // the documented way out of "blocked"
    await expect(choices(page).first()).toBeEnabled({ timeout: 90_000 });
    await page.keyboard.press("1");
    await page.keyboard.press("Enter");

    await expect
      .poll(async () => (await (await page.request.get(`/api/games/${gameId}`)).json()).turn_count,
            { timeout: 90_000 })
      .toBe(turnsBefore + 1);
  });
});
