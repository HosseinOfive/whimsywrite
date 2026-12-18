import { expect, type Locator, type Page } from "@playwright/test";

/**
 * Helpers shared by the specs. Everything here drives the real UI through
 * accessible roles and labels rather than test ids: the suite then fails if a
 * control stops being reachable the way a screen reader or a keyboard reaches
 * it, which is a bug worth failing on (DESIGN.md §11).
 */

/** A user nobody else has. Each run registers its own, so the free tier's
 *  one-active-game limit and the dashboard assertions stay deterministic.
 *
 *  example.com, not example.test: Pydantic's EmailStr uses email-validator,
 *  which refuses reserved special-use names ("The part after the @-sign is a
 *  special-use or reserved name"). RFC 2606 reserves example.com for exactly
 *  this, and it is what the project's own dev users already use. */
export function freshUser() {
  const id = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
  return { email: `e2e-${id}@example.com`, password: "e2e-test-pw-2026" };
}

export type User = ReturnType<typeof freshUser>;

/** Register through the form and land signed in on the dashboard.
 *
 *  If the form refuses instead of navigating, surface the message it showed.
 *  Waiting only for the URL turns every rejected field into an identical
 *  two-minute timeout that says nothing about what was wrong. */
export async function register(page: Page, user: User) {
  await page.goto("/register");
  await page.getByLabel("Email").fill(user.email);
  await page.getByLabel("Password").fill(user.password);
  await page.getByRole("button", { name: "Create account" }).click();
  await settledOrExplain(page, "register");
}

async function settledOrExplain(page: Page, what: string) {
  const arrived = page.waitForURL("**/dashboard", { timeout: 20_000 });
  const refused = page
    .locator('p[id$="-error"]')
    .or(formNote(page))
    .filter({ hasText: /\S/ })
    .first()
    .waitFor({ state: "visible", timeout: 20_000 });

  const outcome = await Promise.race([
    arrived.then(() => "ok" as const).catch(() => "timeout" as const),
    refused.then(() => "refused" as const).catch(() => "timeout" as const),
  ]);
  if (outcome === "ok") return;
  if (outcome === "refused") {
    const why = await page
      .locator('p[id$="-error"]')
      .or(formNote(page))
      .filter({ hasText: /\S/ })
      .first()
      .innerText();
    throw new Error(`${what} was refused by the app: "${why.trim()}"`);
  }
  await arrived; // let Playwright report the real timeout
}

export async function signIn(page: Page, user: User) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(user.email);
  await page.getByLabel("Password").fill(user.password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.waitForURL("**/dashboard");
}

/**
 * Select a genre by clicking its row.
 *
 * The radio itself is .sr-only -- the platform owns the semantics, the row owns
 * the pixels (GenrePicker) -- so .check() waits for a visible input that never
 * appears. Clicking the wrapping <label> is what a person does, and asserting
 * the radio ended up checked keeps the test honest about the result.
 */
export async function pickGenre(page: Page, genre: string) {
  const radio = page.getByRole("radio", { name: new RegExp(genre, "i") });
  await page.locator("label").filter({ has: radio }).click();
  await expect(radio).toBeChecked();
}

/** Create a game and wait for its opening turn, which the page auto-submits. */
export async function startStory(page: Page, genre: string, title: string) {
  await page.goto("/new");
  await pickGenre(page, genre);
  await page.getByLabel("Title").fill(title);
  await page.getByRole("button", { name: "Begin" }).click();
  await page.waitForURL(/\/play\//);
  await waitForTurn(page);
  const id = new URL(page.url()).pathname.split("/").pop()!;
  return id;
}

/**
 * The form-level message (FormNote), and nothing else.
 *
 * Next renders <div role="alert" id="__next-route-announcer__"> on every page
 * for route changes. It is empty and permanent, so a bare getByRole("alert")
 * always matches two elements and trips strict mode. Excluding it by id keeps
 * the role-based query honest rather than reaching for a test id.
 */
export const formNote = (page: Page): Locator =>
  page.locator('[role="alert"]:not(#__next-route-announcer__)');

export const choices = (page: Page): Locator => page.locator("ol li button");

/** A turn is done when its choices are on screen and live again. */
export async function waitForTurn(page: Page) {
  await expect(choices(page).first()).toBeEnabled({ timeout: 90_000 });
  await expect(choices(page)).toHaveCount(3);
}

/**
 * Take a turn using only the keyboard, the way DESIGN.md §8 specifies: the
 * digit moves focus to a row, Enter commits it. Nothing here clicks, so a
 * regression in either half fails the test.
 */
export async function playTurnByKeyboard(page: Page, which: 1 | 2 | 3) {
  const before = await transcriptLength(page);
  await page.keyboard.press(String(which));
  await expect(choices(page).nth(which - 1)).toBeFocused();
  await page.keyboard.press("Enter");
  // The turn is over when a new segment has joined the transcript.
  await expect
    .poll(() => transcriptLength(page), { timeout: 90_000 })
    .toBeGreaterThan(before);
}

export function segments(page: Page): Locator {
  return page.locator('article p[aria-hidden="true"]');
}

export async function transcriptLength(page: Page): Promise<number> {
  return segments(page).count();
}

/**
 * The transcript, once it has stopped moving.
 *
 * StreamingText reveals at a paced 60 chars/s, decoupled from the network, so
 * the tab that just PLAYED a turn is part-way through an animation while a tab
 * that resynced -- or a page that reloaded -- renders the same turn whole with
 * streaming={false}. Reading innerText without waiting compares a finished
 * transcript against an animation frame, and fails on a truncated sentence
 * that is not a bug.
 *
 * Settling is defined as the text being identical across two samples rather
 * than as a fixed sleep, so this stays correct if the pace is ever retuned.
 */
export async function settledTranscript(page: Page): Promise<string[]> {
  let previous: string | null = null;
  for (let i = 0; i < 80; i += 1) {
    const texts = await segments(page).allInnerTexts();
    const joined = texts.join("\u0000");
    if (joined.length > 0 && joined === previous) return texts;
    previous = joined;
    await page.waitForTimeout(250);
  }
  throw new Error("the transcript never stopped revealing");
}

export const endingLink = (page: Page): Locator =>
  page.getByRole("link", { name: "Back to your stories" });

/** Play until the story ends, with a ceiling so a broken fake can't loop forever. */
export async function playToEnding(page: Page, maxTurns = 8) {
  for (let i = 0; i < maxTurns; i += 1) {
    if (await endingLink(page).isVisible()) return i;
    await playTurnByKeyboard(page, 1);
  }
  throw new Error(`story did not end within ${maxTurns} turns`);
}
