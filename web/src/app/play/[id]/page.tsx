import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { AppHeader } from "@/components/AppHeader";
import { ApiError } from "@/lib/api/errors";
import { serverApi } from "@/lib/api/server";
import { getCurrentUser } from "@/lib/api/me";
import type { GameDetail } from "@/lib/api/types";
import { PlayClient } from "./PlayClient";

export const metadata: Metadata = { title: "Reading" };

export default async function PlayPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const returnTo = `/play/${id}`;

  let game: GameDetail;
  try {
    game = await serverApi<GameDetail>(`/games/${id}`, returnTo);
  } catch (err) {
    // The gateway answers 404 both for "no such game" and "not yours", so this
    // page cannot tell them apart either -- which is the point. Anything else,
    // including the redirect serverApi throws on a 401, is rethrown untouched.
    if (err instanceof ApiError && err.status === 404) notFound();
    throw err;
  }

  // Two round trips, not one: /auth/me reads the JWT's claims and touches no
  // table, and the alternative is putting the tier into the game payload, where
  // it does not belong. getCurrentUser is cached per render, so the identical
  // call inside AppHeader below costs nothing -- hence the shared returnTo.
  const me = await getCurrentUser(returnTo);

  return (
    // The genre switches --rubric and nothing else (DESIGN.md §4). An unknown
    // genre simply matches no selector, which leaves the default vermilion.
    <div data-genre={game.genre}>
      {/* Wide enough to hold the §6 layout whole: the 66ch story measure, the
          gap-12 between, the 220px margin column, and px-6 either side. At
          max-w-4xl the grid had to squeeze the story to 580px (49.9ch) to fit
          the margin, which is the opposite of what the margin is for. */}
      <main className="mx-auto max-w-[calc(var(--measure-story)+316px)] px-6 py-8">
        <AppHeader returnTo={returnTo} />
        <PlayClient initial={game} tier={me.tier} />
      </main>
    </div>
  );
}
