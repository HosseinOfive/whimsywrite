"use client";

import Link from "next/link";
import { TiltCard } from "@/components/motion/TiltCard";
import type { GameSummary } from "@/lib/api/types";

/**
 * One story as a "volume" on the shelf (DESIGN.md §8): the system's only card,
 * because it is the only independently actionable item. The whole block is the
 * link, which also keeps the touch target well past 44px.
 *
 * `.rubric` here is the typographic class (small caps, ink-soft), not the red:
 * the genre label costs the page nothing from its one-rubric budget.
 */
export function Volume({ game }: { game: GameSummary }) {
  return (
    <TiltCard className="bg-paper-2">
      <Link href={`/play/${game.id}`} className="press-soft block p-4">
        <p className="rubric">{game.genre}</p>
        <p className="mt-1 font-serif text-body text-ink">{game.title}</p>
        <p className="mt-2 text-meta tabular-nums text-ink-soft">
          {/* A story created but not yet opened really is on no turn at all;
              "turn 0 · 0%" would be a number standing in for a missing state. */}
          {game.turn_count === 0 ? "not yet begun" : `turn ${game.turn_count} · ${game.progress}%`}
        </p>
      </Link>
    </TiltCard>
  );
}
