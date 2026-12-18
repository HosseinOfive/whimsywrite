import { expect, test } from "@playwright/test";
import {
  choices,
  endingLink,
  freshUser,
  playToEnding,
  register,
  segments,
  settledTranscript,
  startStory,
  transcriptLength,
  waitForTurn,
} from "./fixtures";

/**
 * The whole arc, keyboard only: register, start a story, play it to its ending,
 * and find it filed on the dashboard.
 *
 * This is the test the build plan asks for, and it doubles as the proof for the
 * step 8 focus work: every choice is taken with a digit and Enter, which only
 * succeeds if focus comes back to the rows after each turn.
 */
test("a new reader can register, play a story to its ending, and find it on the shelf", async ({
  page,
}) => {
  const user = freshUser();
  await register(page, user);

  await expect(page.getByRole("heading", { name: "Your stories" })).toBeVisible();
  // Nothing written yet: the empty state is a sentence, not an illustration.
  await expect(page.getByText("Nothing has been written yet.")).toBeVisible();

  const title = "The Ledger at Low Terrace";
  await startStory(page, "cyberpunk", title);

  // The opening turn wrote itself: one segment, three choices, progress on the rule.
  await expect(segments(page)).toHaveCount(1);
  await expect(choices(page)).toHaveCount(3);
  await expect(page.getByRole("progressbar")).toHaveAttribute("aria-valuenow", /\d+/);

  const turnsPlayed = await playToEnding(page);
  expect(turnsPlayed).toBeGreaterThan(0);

  // The ending ceremony: a rubric label, the summary, and the way back.
  await expect(page.getByText(/the story reached its ending/i)).toBeVisible();
  await expect(endingLink(page)).toBeVisible();
  // Ended means no choices left to take.
  await expect(choices(page)).toHaveCount(0);
  await expect(page.getByRole("progressbar")).toHaveAttribute("aria-valuenow", "100");

  // Step 8's other half: when the story ends, the keyboard reader is handed the
  // ending rather than dropped to the top of the document.
  const focusedTag = await page.evaluate(() => document.activeElement?.tagName);
  expect(focusedTag).toBe("SECTION");

  await endingLink(page).click();
  await page.waitForURL("**/dashboard");
  await expect(page.getByRole("heading", { name: "Completed" })).toBeVisible();
  await expect(page.getByRole("link", { name: new RegExp(title, "i") })).toBeVisible();
  await expect(page.getByText(/100%/)).toBeVisible();
});

test("a reload mid-story rebuilds the transcript exactly", async ({ page }) => {
  const user = freshUser();
  await register(page, user);
  await startStory(page, "fantasy", "A Reload Mid-Sentence");

  // Two turns in, so there is history to rebuild rather than a single segment.
  await page.keyboard.press("2");
  await page.keyboard.press("Enter");
  await expect.poll(() => transcriptLength(page), { timeout: 90_000 }).toBe(2);

  const before = await settledTranscript(page);
  const progressBefore = await page
    .getByRole("progressbar")
    .getAttribute("aria-valuenow");

  await page.reload();
  await waitForTurn(page);

  // Exactly: same segments, same order, same text. Nothing re-animated into a
  // half-revealed state, nothing duplicated by the opening-turn auto-submit.
  expect(await settledTranscript(page)).toEqual(before);
  await expect(page.getByRole("progressbar")).toHaveAttribute(
    "aria-valuenow",
    progressBefore!,
  );
});
