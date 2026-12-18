import { expect, test } from "@playwright/test";
import { formNote, freshUser, pickGenre, register, startStory } from "./fixtures";

/**
 * Locked genres are shown, not hidden, and they say why (DESIGN.md §10). The
 * tier rule itself belongs to the gateway, so the second test tampers with the
 * form to prove the UI is a courtesy rather than the control.
 */
test("a locked genre names its reason and cannot be chosen", async ({ page }) => {
  await register(page, freshUser());
  await page.goto("/new");

  // Visible, and it says what it needs rather than showing a padlock.
  await expect(page.getByText("Horror is a premium genre.")).toBeVisible();

  const horror = page.getByRole("radio", { name: /horror/i });
  await expect(horror).toBeDisabled();

  // The genres a free reader may actually play are still there and selectable.
  await expect(page.getByRole("radio", { name: /cyberpunk/i })).toBeEnabled();
  await expect(page.getByRole("radio", { name: /fantasy/i })).toBeEnabled();
});

test("the gateway, not the form, is what refuses a locked genre", async ({ page }) => {
  await register(page, freshUser());
  await page.goto("/new");

  // Re-enable the radio and select it the way a tampered client would.
  await page.evaluate(() => {
    const inputs = [...document.querySelectorAll<HTMLInputElement>('input[name="genre_id"]')];
    const locked = inputs.find((i) => i.disabled);
    if (!locked) throw new Error("expected a disabled genre to tamper with");
    locked.disabled = false;
    locked.click();
  });
  await page.getByLabel("Title").fill("Tampered");
  await page.getByRole("button", { name: "Begin" }).click();

  // 403 from the gateway, shown as the sentence it sent.
  await expect(formNote(page)).toContainText(/premium tier/i);
  await expect(page).toHaveURL(/\/new$/);
});

test("the free tier's one-story limit is explained, not just refused", async ({ page }) => {
  await register(page, freshUser());
  await startStory(page, "cyberpunk", "The First And Only");

  // A free reader gets one active story; the second attempt must say so.
  await page.goto("/new");
  await pickGenre(page, "fantasy");
  await page.getByLabel("Title").fill("One Too Many");
  await page.getByRole("button", { name: "Begin" }).click();

  const note = formNote(page);
  await expect(note).toBeVisible();
  await expect(note).toContainText(/free/i);
});
