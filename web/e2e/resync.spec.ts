import { expect, test } from "@playwright/test";
import {
  choices,
  formNote,
  freshUser,
  register,
  settledTranscript,
  startStory,
  transcriptLength,
  waitForTurn,
} from "./fixtures";

/**
 * Two tabs on the same story. One plays a turn; the other is now holding a
 * stale turn_number, and the gateway answers its submit with a 409 carrying
 * {error, turn_count}. The page must resync rather than argue.
 *
 * Both tabs are pages in the SAME browser context, so they share the httpOnly
 * cookie exactly as two real tabs would.
 */
test("a second tab resyncs instead of double-playing a turn", async ({ context }) => {
  const first = await context.newPage();
  await register(first, freshUser());
  const gameId = await startStory(first, "cyberpunk", "Two Tabs, One Ledger");

  // The second tab opens on the same story, at the same turn.
  const second = await context.newPage();
  await second.goto(`/play/${gameId}`);
  await waitForTurn(second);
  expect(await transcriptLength(second)).toBe(1);

  // Tab one takes the turn.
  await first.keyboard.press("1");
  await first.keyboard.press("Enter");
  await expect.poll(() => transcriptLength(first), { timeout: 90_000 }).toBe(2);

  // Tab two now submits against a turn number that has already been used.
  await second.keyboard.press("2");
  await second.keyboard.press("Enter");

  // It must pick up the real story, and say so in the interface's voice --
  // no "something went wrong", no silent swallow (DESIGN.md §10).
  const note = formNote(second);
  await expect(note).toBeVisible({ timeout: 90_000 });
  await expect(note).toContainText(/already (been )?played|picking up/i);

  // Resynced: same transcript as the tab that actually played the turn.
  await expect.poll(() => transcriptLength(second), { timeout: 60_000 }).toBe(2);
  expect(await settledTranscript(second)).toEqual(await settledTranscript(first));

  // And it is playable again from where the story really is.
  await expect(choices(second).first()).toBeEnabled();
});
