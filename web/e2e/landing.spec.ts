import { expect, test } from "@playwright/test";
import { freshUser, register } from "./fixtures";

/**
 * The landing call to action reads the session cookie's presence, so it has two
 * states and both have to be right: the signed-out one must not send a stranger
 * to a sign-in form, and the signed-in one must not invite a returning reader to
 * register again.
 *
 * Asserting the href as well as the label matters here. Either half can regress
 * on its own -- a label changed without its destination reads correctly and goes
 * to the wrong place, which is the failure a person would notice last.
 */
test("a visitor with no session is invited to register, and can still sign in", async ({ page }) => {
  await page.goto("/");

  const cta = page.getByRole("link", { name: "Begin a story" });
  await expect(cta).toBeVisible();
  await expect(cta).toHaveAttribute("href", "/register");

  // The returning reader is not stranded: the second route is a plain link.
  await expect(page.getByRole("link", { name: "Sign in" })).toHaveAttribute("href", "/login");
});

test("a visitor with a session is sent onward, not asked to register", async ({ page }) => {
  await register(page, freshUser()); // leaves the sf2_token cookie on the context
  await page.goto("/");

  const cta = page.getByRole("link", { name: "Continue your stories" });
  await expect(cta).toBeVisible();
  await expect(cta).toHaveAttribute("href", "/dashboard");

  // No second action: a reader who is already signed in is not offered sign-in.
  await expect(page.getByRole("link", { name: "Sign in" })).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Begin a story" })).toHaveCount(0);
});
