import { cookies } from "next/headers";
import Link from "next/link";
import { MagneticCTA } from "@/components/motion/MagneticCTA";
import { AUTH_COOKIE } from "@/lib/auth-cookie";

/**
 * The call to action is this page's single rubric element, and the only magnetic
 * one in the system (DESIGN.md §8). It says two different things depending on
 * whether the visitor has a session, so reading the cookie makes this page
 * dynamic -- accepted, because one honest action beats a link that is wrong for
 * half of the people who click it.
 *
 * Presence of the cookie is all that is read, never its contents: this file does
 * not decode the JWT, and the gateway stays the only place that judges a token
 * (CLAUDE.md). So "signed in" here means "has something that looks like a
 * session", which is exactly the confidence the wording needs.
 *
 * An expired cookie is therefore sent to /dashboard, where serverApi() turns the
 * gateway's 401 into /login?next=/dashboard. That is the correct destination and
 * it cannot loop, because /login and /register never redirect a signed-in reader
 * away -- the very property that makes the signed-out branch point at /register
 * safe.
 */
export default async function LandingPage() {
  const signedIn = (await cookies()).has(AUTH_COOKIE);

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
        {signedIn ? (
          <MagneticCTA href="/dashboard">Continue your stories</MagneticCTA>
        ) : (
          <>
            <MagneticCTA href="/register">Begin a story</MagneticCTA>
            <p className="mt-6 text-body text-ink-soft">
              Already have an account?{" "}
              <Link href="/login" className="tap text-ink underline underline-offset-4">
                Sign in
              </Link>
              .
            </p>
          </>
        )}
      </div>
    </main>
  );
}
