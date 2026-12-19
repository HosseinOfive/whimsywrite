import Link from "next/link";
import { MagneticCTA } from "@/components/motion/MagneticCTA";

/**
 * The call to action is this page's single rubric element, and the only magnetic
 * one in the system (DESIGN.md §8). It points at /register, because this page is
 * read overwhelmingly by first-time visitors, and the sign-in line beneath it
 * carries the returning reader. Neither href reads the session, so the page stays
 * static: /register and /login deliberately never redirect a signed-in reader
 * away, since an expired cookie would make that a loop.
 */
export default function LandingPage() {
  return (
    <main className="mx-auto flex min-h-dvh max-w-2xl flex-col justify-center px-6 py-16">
      <p className="rubric">WhimsyWrite</p>
      <h1 className="mt-2 max-w-[66ch] font-serif text-title">Stories written as you read them.</h1>
      <p className="mt-6 max-w-[66ch] font-serif text-story text-ink">
        A team of agents writes each turn between your choices: one keeps the world&apos;s facts
        straight, one moves the characters, one decides when the story has earned its ending. You
        decide what happens next.
      </p>

      <div className="mt-10">
        <MagneticCTA href="/register">Begin a story</MagneticCTA>
        <p className="mt-6 text-body text-ink-soft">
          Already have an account?{" "}
          <Link href="/login" className="tap text-ink underline underline-offset-4">
            Sign in
          </Link>
          .
        </p>
      </div>
    </main>
  );
}
