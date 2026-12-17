import Link from "next/link";
import { SignOutButton } from "./SignOutButton";

/**
 * The signed-in chrome: wordmark and sign-out, over a hairline. No rubric here,
 * so each page below keeps its own single rubric use (DESIGN.md §3).
 */
export function AppHeader() {
  return (
    <header className="flex items-baseline justify-between border-b border-rule pb-4">
      <Link href="/dashboard" className="rubric hover:text-ink">
        StoryForge
      </Link>
      <SignOutButton />
    </header>
  );
}
