import Link from "next/link";
import { getCurrentUser } from "@/lib/api/me";
import { tierAllows } from "@/lib/tiers";
import { SignOutButton } from "./SignOutButton";

/**
 * The signed-in chrome: wordmark, an admin link for those who have one, and
 * sign-out, over a hairline. No rubric here beyond the wordmark, so each page
 * below keeps its own single rubric use (DESIGN.md §3).
 *
 * The admin link is hidden from everyone else, but hiding is not the control:
 * /admin's own routes are behind require_tier("admin") in the gateway, so typing
 * the URL gets a non-admin nothing.
 */
export async function AppHeader({ returnTo = "/dashboard" }: { returnTo?: string }) {
  const me = await getCurrentUser(returnTo);

  return (
    <header className="flex items-baseline justify-between border-b border-rule pb-4">
      <Link href="/dashboard" className="tap rubric hover:text-ink">
        WhimsyWrite
      </Link>
      <div className="flex items-baseline gap-6">
        {tierAllows(me.tier, "admin") && (
          <Link href="/admin" className="tap rubric hover:text-ink">
            workshop
          </Link>
        )}
        <SignOutButton />
      </div>
    </header>
  );
}
