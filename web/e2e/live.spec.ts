import { expect, test } from "@playwright/test";
import {
  choices,
  endingLink,
  freshUser,
  register,
  settledTranscript,
  startStory,
} from "./fixtures";

/**
 * The one test that spends money. Run it on purpose:
 *
 *   docker compose up -d --build                      # the real stack, no FAKE_LLM
 *   MAX_TURNS_FREE=2 docker compose up -d ending-evaluator
 *   npm run e2e:live
 *
 * It exists because the faked suite, by construction, can never catch a change
 * in what OpenAI actually returns: a schema drift, a refusal, a model that
 * stops honouring the progress range. Two paid turns is the smallest thing that
 * still exercises the real path end to end.
 *
 * MAX_TURNS_FREE=2 makes turn_limit fire after two turns instead of ten, which
 * is also the ending the faked suite never reaches -- it always ends on
 * progress_100 -- so the two tiers cover one ending each.
 */
test("@live a real story reaches a turn_limit ending", async ({ page }) => {
  test.slow(); // real turns take ~8s each

  await register(page, freshUser());
  await startStory(page, "cyberpunk", "A Real One");

  // Turn two is the last one the override allows.
  await page.keyboard.press("1");
  await page.keyboard.press("Enter");
  await expect(endingLink(page)).toBeVisible({ timeout: 120_000 });

  // The copy for this ending differs from progress_100's, which is the point.
  await expect(page.getByText(/the story closed at its last page/i)).toBeVisible();
  await expect(choices(page)).toHaveCount(0);

  // Real prose, not a stub: two distinct segments of a sensible length.
  // settledTranscript, not a raw read: the closing segment is still being
  // revealed at 60 chars/s when the ending ceremony appears, so reading it
  // immediately measures the animation rather than what the model wrote.
  const texts = await settledTranscript(page);
  expect(texts).toHaveLength(2);
  for (const t of texts) expect(t.length).toBeGreaterThan(120);
  expect(texts[0]).not.toEqual(texts[1]);
});
