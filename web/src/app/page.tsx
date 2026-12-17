import Link from "next/link";
import { MagneticCTA } from "@/components/motion/MagneticCTA";

/**
 * The call to action is this page's single rubric element, and the only magnetic
 * one in the system (DESIGN.md §8). It points at /dashboard rather than /login so
 * one link serves both visitors: proxy.ts sends anyone without a cookie to
 * /login?next=/dashboard, and signed-in readers go straight to their shelf. The
 * page itself stays static, with no need to read the session to pick a href.
 */
export default function LandingPage() {
  return (
    <main className="mx-auto flex min-h-dvh max-w-2xl flex-col justify-center px-6 py-16">
      <p className="rubric">StoryForge</p>
      <h1 className="mt-2 max-w-[66ch] font-serif text-title">Stories written as you read them.</h1>
      <p className="mt-6 max-w-[66ch] font-serif text-story text-ink">
        A team of agents writes each turn between your choices: one keeps the world&apos;s facts
        straight, one moves the characters, one decides when the story has earned its ending. You
        decide what happens next.
      </p>

      <div className="mt-12 flex items-baseline gap-8">
        <MagneticCTA href="/dashboard">Begin a story</MagneticCTA>
        <Link href="/login" className="tap text-body text-ink underline underline-offset-4">
          Sign in
        </Link>
      </div>
    </main>
  );
}
