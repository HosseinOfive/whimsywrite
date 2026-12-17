"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { ProgressRule } from "@/components/motion/ProgressRule";
import { StreamingText } from "@/components/motion/StreamingText";
import { FormNote } from "@/components/ui/FormNote";
import { api } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { tierAllows } from "@/lib/tiers";
import type { GameDetail, TurnEntry, TurnResult } from "@/lib/api/types";
import { Choices } from "./Choices";
import { EndingRule } from "./EndingRule";
import { Narration } from "./Narration";

type Phase = "idle" | "submitting" | "waiting";

const POLL_MS = 3000;
// TURN_LOCK_TTL_SECONDS is 120 in the gateway. Polling a little past that is the
// point at which a holder that died has certainly released the lock, so waiting
// any longer would just look broken.
const POLL_LIMIT = 45;

/** Replace a turn we already hold (a replay returns the committed one) or append it. */
function upsertTurn(turns: TurnEntry[], entry: TurnEntry): TurnEntry[] {
  const i = turns.findIndex((t) => t.turn_id === entry.turn_id || t.turn_number === entry.turn_number);
  if (i === -1) return [...turns, entry];
  const next = turns.slice();
  next[i] = entry;
  return next;
}

export function PlayClient({ initial, tier }: { initial: GameDetail; tier: string }) {
  const [game, setGame] = useState<GameDetail>(initial);
  const [phase, setPhase] = useState<Phase>("idle");
  const [note, setNote] = useState<string | null>(null);
  const [committed, setCommitted] = useState<string | null>(null);

  // Which turn is allowed to animate: only one this session actually produced.
  // Anything rebuilt from a snapshot renders instantly, which is StreamingText's
  // contract -- text already shown must never animate again.
  const [liveTurnId, setLiveTurnId] = useState<string | null>(null);

  const gameId = initial.id;
  const ended = game.status === "ended";
  const lastTurn = game.turns.at(-1);

  const resync = useCallback(
    async (message: string | null) => {
      try {
        const fresh = await api<GameDetail>(`/games/${gameId}`);
        setGame(fresh);
        setLiveTurnId(null); // a resync is history, however fresh it is
        setCommitted(null);
        setPhase("idle");
        setNote(message);
      } catch {
        setPhase("idle");
        setCommitted(null);
        setNote("StoryForge couldn't be reached. Try again in a moment.");
      }
    },
    [gameId],
  );

  const submit = useCallback(
    async (choice: string, turnNumber: number) => {
      setPhase("submitting");
      setNote(null);
      setCommitted(choice === "" ? null : choice);
      try {
        const result = await api<TurnResult>(`/games/${gameId}/turn`, {
          method: "POST",
          json: { turn_number: turnNumber, choice },
        });
        setGame((g) => ({
          ...g,
          turn_count: Math.max(g.turn_count, turnNumber),
          progress: result.progress,
          status: result.should_end ? "ended" : g.status,
          ending_type: result.ending_type,
          ending_summary: result.ending_summary,
          choices: result.choices,
          turns: upsertTurn(g.turns, {
            turn_id: result.turn_id,
            turn_number: turnNumber,
            user_choice: choice === "" ? null : choice, // the opening turn stores NULL
            story_segment: result.story_segment,
          }),
        }));
        setLiveTurnId(result.turn_id);
        setCommitted(null);
        setPhase("idle");
        return;
      } catch (err) {
        if (err instanceof ApiError && err.status === 409) {
          const detail = err.detail as { turn_count?: number } | null;
          const serverCount = typeof detail?.turn_count === "number" ? detail.turn_count : null;
          // Both 409s carry the same {error, turn_count}, so the words are not a
          // safe discriminator -- the number is. The gateway always reports the
          // CURRENT count. We submitted turnNumber, i.e. our count plus one, so a
          // reported count of turnNumber - 1 means our numbering was right and the
          // turn is merely locked by a request still running: wait for it. Any
          // other value means we are behind and have to resync.
          if (serverCount === turnNumber - 1) {
            setPhase("waiting");
            setNote("This turn is already being written. The page will catch up on its own.");
            return;
          }
          await resync("This turn was already played elsewhere. Picking up where the story is now.");
          return;
        }
        setCommitted(null);
        setPhase("idle");
        if (err instanceof ApiError && err.status === 400) {
          // Ended somewhere else while we were reading it.
          await resync("This story has already ended.");
        } else if (err instanceof ApiError && err.status === 404) {
          setNote("This story is no longer here.");
        } else if (err instanceof ApiError && typeof err.detail === "string") {
          setNote(err.detail); // 502: the gateway's own sentence about the engine
        } else {
          setNote("StoryForge couldn't be reached. Try again in a moment.");
        }
      }
    },
    [gameId, resync],
  );

  // The opening turn writes itself. The ref, not the state, is the guard: React
  // StrictMode mounts, unmounts and remounts this component in development, and a
  // state flag would be back to its initial value on the second pass -- two
  // requests, one of which is a paid-for turn.
  const openingSent = useRef(false);
  useEffect(() => {
    if (game.turn_count !== 0 || game.status !== "active" || openingSent.current) return;
    openingSent.current = true;
    void submit("", 1);
  }, [game.turn_count, game.status, submit]);

  // Lock-busy wait: poll the snapshot until the turn someone else is writing lands.
  useEffect(() => {
    if (phase !== "waiting") return;
    const known = game.turn_count;
    let attempts = 0;
    let stop = false;

    const timer = setInterval(async () => {
      attempts += 1;
      try {
        const fresh = await api<GameDetail>(`/games/${gameId}`);
        if (stop) return;
        if (fresh.turn_count > known) {
          setGame(fresh);
          setLiveTurnId(null);
          setCommitted(null);
          setPhase("idle");
          setNote("That turn was written in another tab. Picking up where the story is now.");
          return;
        }
      } catch {
        // A blip mid-wait is not an answer either way; keep waiting.
      }
      if (!stop && attempts >= POLL_LIMIT) {
        setPhase("idle");
        setCommitted(null);
        setNote("That turn hasn't arrived. Choose again to continue.");
      }
    }, POLL_MS);

    return () => {
      stop = true;
      clearInterval(timer);
    };
  }, [phase, game.turn_count, gameId]);

  const busy = phase !== "idle";
  // Only ceremonial when the ending happened here, in front of the reader.
  const endedThisSession = ended && liveTurnId !== null && lastTurn?.turn_id === liveTurnId;

  return (
    <>
      <ProgressRule progress={game.progress} turn={game.turn_count} />

      <h1 className="mt-8 font-serif text-title">{game.title}</h1>
      <p className="rubric mt-1">{game.genre}</p>

      {note && (
        <div className="mt-8">
          <FormNote>{note}</FormNote>
        </div>
      )}

      <div className="mt-8 max-w-[66ch]">
        {game.turns.map((turn) => (
          <article key={turn.turn_id} className="mt-8 first:mt-0">
            {turn.user_choice && (
              // The player's choice reads as the narrator's aside, not as UI.
              <p className="mb-4 font-serif text-story italic text-ink-soft">{turn.user_choice}</p>
            )}
            <StreamingText
              text={turn.story_segment}
              streaming={turn.turn_id === liveTurnId}
              className={`font-serif text-story text-ink ${
                turn.turn_number === 1 ? "dropcap" : "pilcrow"
              }`}
            />
          </article>
        ))}
      </div>

      {phase === "submitting" && (
        // One note, for one real in-flight request. Step 6 replaces it with the
        // graph's actual stage events; until those exist, inventing three of them
        // would be an indicator reporting nothing (§12 item 5).
        <p className="marginalia mt-8 max-w-[66ch]" aria-live="polite">
          the page is being written…
        </p>
      )}

      {!ended && game.choices.length > 0 && (
        <div className="max-w-[66ch]">
          <Choices
            choices={game.choices}
            committed={committed}
            busy={busy}
            onCommit={(choice) => void submit(choice, game.turn_count + 1)}
          />
        </div>
      )}

      {ended && (
        <section className="mt-12 max-w-[66ch]">
          <EndingRule draw={endedThisSession} />
          {game.ending_type && (
            <p className="rubric mt-8">
              {game.ending_type === "progress_100"
                ? "the story reached its ending"
                : "the story closed at its last page"}
            </p>
          )}
          {game.ending_summary && (
            <p className="mt-2 font-serif text-story text-ink">{game.ending_summary}</p>
          )}
          <Link
            href="/dashboard"
            className="press mt-8 inline-block border border-ink px-4 py-2 font-sans text-body text-ink hover:bg-paper-2"
          >
            Back to your stories
          </Link>
        </section>
      )}

      {/* Narration is premium-only at the gateway, so it is not rendered at all
          below that tier -- no disabled control advertising a tier you lack.
          tierAllows, not tier === "premium": admin outranks premium there too. */}
      {tierAllows(tier, "premium") && lastTurn && <Narration turnId={lastTurn.turn_id} />}
    </>
  );
}
