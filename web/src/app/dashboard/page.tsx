import type { Metadata } from "next";
import Link from "next/link";
import { AppHeader } from "@/components/AppHeader";
import { serverApi } from "@/lib/api/server";
import type { GameSummary } from "@/lib/api/types";
import { Volume } from "./Volume";

export const metadata: Metadata = { title: "Your stories" };

export default async function DashboardPage() {
  // One request, partitioned here, rather than ?status=active plus ?status=ended:
  // two round trips for the same rows, and they could disagree if a story ended
  // between them. The gateway already orders newest first, which filtering keeps.
  const games = await serverApi<GameSummary[]>("/games", "/dashboard");
  const active = games.filter((g) => g.status === "active");
  const ended = games.filter((g) => g.status === "ended");

  return (
    <main className="mx-auto max-w-4xl px-6 py-8">
      <AppHeader />

      <div className="mt-12 flex items-baseline justify-between gap-6">
        <h1 className="font-serif text-title">Your stories</h1>
        <Link
          href="/new"
          className="press shrink-0 border border-ink px-4 py-2 font-sans text-body text-ink hover:bg-paper-2"
        >
          Begin a story
        </Link>
      </div>

      {games.length === 0 ? (
        // Empty state: a sentence and the way out of it. No illustration (§8).
        <p className="mt-8 max-w-[66ch] text-body text-ink-soft">
          Nothing has been written yet.{" "}
          <Link href="/new" className="text-ink underline underline-offset-4">
            Begin a story
          </Link>{" "}
          and this shelf fills up.
        </p>
      ) : (
        <>
          <Shelf heading="Active" games={active} />
          <Shelf heading="Completed" games={ended} />
        </>
      )}
    </main>
  );
}

/** A section of the shelf. Renders nothing when empty: an "Active (0)" heading
 *  would be an indicator that reports no real state (DESIGN.md §12 item 5). */
function Shelf({ heading, games }: { heading: string; games: GameSummary[] }) {
  if (games.length === 0) return null;
  return (
    <section className="mt-12">
      <h2 className="rubric border-b border-rule pb-2">{heading}</h2>
      <ul className="mt-6 grid gap-6 sm:grid-cols-2 lg:grid-cols-3">
        {games.map((game) => (
          <li key={game.id}>
            <Volume game={game} />
          </li>
        ))}
      </ul>
    </section>
  );
}
