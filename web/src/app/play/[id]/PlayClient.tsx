"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { ProgressRule } from "@/components/motion/ProgressRule";
import { StreamingText } from "@/components/motion/StreamingText";
import { FormNote } from "@/components/ui/FormNote";
import { api } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { spendCapDetail } from "@/lib/api/types";
import { dailyTurnCapNote, TURNS_UNAVAILABLE } from "@/lib/copy";
import { tierAllows } from "@/lib/tiers";
import { streamTurn } from "@/lib/api/stream";
import type { GameDetail, TurnEntry, TurnResult } from "@/lib/api/types";
import { UNREACHABLE } from "@/lib/copy";
import { Choices } from "./Choices";
import { applyStage, Marginalia, type Note } from "./Marginalia";
import { EndingRule } from "./EndingRule";
import { Narration } from "./Narration";

// "blocked" is terminal for this page load: a daily spend cap was reached, or the
// gateway could not check one. It makes `busy` true, which is the whole point --
// every choice row renders disabled with no committed marker, so the options stay
// READABLE (the reader can see what they would have picked) while being
// uncommittable. A reload is the way out, because by then the answer may have
// changed, and this page has no business polling a cap that resets at midnight.
type Phase = "idle" | "submitting" | "waiting" | "blocked";

const POLL_MS = 3000;
// TURN_LOCK_TTL_SECONDS is 120 in the gateway. Polling a little past that is the
// point at which a holder that died has certainly released the lock, so waiting
// any longer would just look broken.
const POLL_LIMIT = 45;

/** Replace a turn we already hold (a replay returns the committed one) or append it. */
function upsertTurn(turns: TurnEntry[], entry: TurnEntry): TurnEntry[] {
  const i = turns.findIndex(
    (t) => t.turn_id === entry.turn_id || t.turn_number === entry.turn_number,
  );
  if (i === -1) return [...turns, entry];
  const next = turns.slice();
  next[i] = entry;
  return next;
}

export function PlayClient({
  initial,
  tier,
}: {
  initial: GameDetail;
  tier: string;
}) {
  const [game, setGame] = useState<GameDetail>(initial);
  const [phase, setPhase] = useState<Phase>("idle");
  const [note, setNote] = useState<string | null>(null);
  const [committed, setCommitted] = useState<string | null>(null);

  // Stage notes for the turn being written. Cleared at the start of each turn,
  // because they describe that turn and no other.
  const [notes, setNotes] = useState<Note[]>([]);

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
        setNote(UNREACHABLE);
      }
    },
    [gameId],
  );

  const submit = useCallback(
    async (choice: string, turnNumber: number) => {
      setPhase("submitting");
      setNote(null);
      setNotes([]);
      setCommitted(choice === "" ? null : choice);
      try {
        let arrived: TurnResult | null = null;

        for await (const event of streamTurn(`/games/${gameId}/turn/stream`, {
          turn_number: turnNumber,
          choice,
        })) {
          if (event.event === "stage") {
            // Only notes whose event actually arrived are ever shown (§8).
            setNotes((current) => applyStage(current, event.data));
          } else if (event.event === "segment") {
            // The gateway sends this the moment the turn is committed, before the
            // post-commit memory work, so the page appears as early as it honestly can.
            const result = event.data;
            arrived = result;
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
          } else if (event.event === "error") {
            // The response began with a 200, so a failure mid-run can only arrive
            // as an event. Rethrown as the same ApiError a non-2xx would have
            // produced, so one catch below handles both.
            throw new ApiError(event.data.status, event.data.detail);
          }
        }

        if (arrived === null) {
          // The stream ended without committing anything: treat it as a failed
          // turn rather than silently leaving the page mid-submit.
          throw new ApiError(
            502,
            "That turn didn't finish. Choose again in a moment.",
          );
        }
        setPhase("idle");
        return;
      } catch (err) {
        if (err instanceof ApiError && err.status === 409) {
          const detail = err.detail as { turn_count?: number } | null;
          const serverCount =
            typeof detail?.turn_count === "number" ? detail.turn_count : null;
          // Both 409s carry the same {error, turn_count}, so the words are not a
          // safe discriminator -- the number is. The gateway always reports the
          // CURRENT count. We submitted turnNumber, i.e. our count plus one, so a
          // reported count of turnNumber - 1 means our numbering was right and the
          // turn is merely locked by a request still running: wait for it. Any
          // other value means we are behind and have to resync.
          if (serverCount === turnNumber - 1) {
            setPhase("waiting");
            setNote(
              "This turn is already being written. The page will catch up on its own.",
            );
            return;
          }
          await resync(
            "This turn was already played elsewhere. Picking up where the story is now.",
          );
          return;
        }
        setCommitted(null);

        // A daily spend cap, or a cap that could not be checked. Terminal for
        // this page load: unlike the lock-busy 409, there is nothing to poll
        // for -- the answer changes at midnight, or when Redis comes back, and
        // neither is worth a timer on a story page. The transcript stays, the
        // choices stay readable but inert (see the Phase type), and a reload is
        // the way forward.
        const cap =
          err instanceof ApiError && err.status === 503
            ? spendCapDetail(err.detail)
            : null;
        if (cap) {
          setPhase("blocked");
          setNote(
            cap.error === "daily_turn_cap"
              ? dailyTurnCapNote("resets_at" in cap ? cap.resets_at : undefined)
              : TURNS_UNAVAILABLE,
          );
          return;
        }

        setPhase("idle");
        if (err instanceof ApiError && err.status === 400) {
          // Ended somewhere else while we were reading it.
          await resync("This story has already ended.");
        } else if (err instanceof ApiError && err.status === 404) {
          setNote("This story is no longer here.");
        } else if (err instanceof ApiError && typeof err.detail === "string") {
          setNote(err.detail); // 502: the gateway's own sentence about the engine
        } else {
          setNote(UNREACHABLE);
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
    if (
      game.turn_count !== 0 ||
      game.status !== "active" ||
      openingSent.current
    )
      return;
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
          setNote(
            "That turn was written in another tab. Picking up where the story is now.",
          );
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

  // The ending replaces the choices entirely, so the restore Choices does for
  // itself can't help there: it unmounts. Same rule, one level up.
  const endingSection = useRef<HTMLElement>(null);
  const endingTakesFocus = useRef(false);

  const busy = phase !== "idle";
  // Only ceremonial when the ending happened here, in front of the reader.
  const endedThisSession =
    ended && liveTurnId !== null && lastTurn?.turn_id === liveTurnId;

  useEffect(() => {
    if (!endedThisSession || !endingTakesFocus.current) return;
    endingTakesFocus.current = false;
    endingSection.current?.focus();
    // endedThisSession, not `ended`: re-reading a finished story is a page load,
    // nobody's focus to move. The ref is only ever set by a keyboard commit, so a
    // mouse reader is left where they were, and a reload clears it with the page.
  }, [endedThisSession]);

  return (
    <>
      <ProgressRule progress={game.progress} turn={game.turn_count} />

      <h1 className="mt-8 font-serif text-title">{game.title}</h1>
      <p className="rubric mt-1">{game.genre}</p>

      {/* Constrained to the story measure: a note that ran the full page width
          would set its own, wider line length than the text it is about. */}
      {note && (
        <div className="mt-8 max-w-(--measure-story)">
          <FormNote>{note}</FormNote>
        </div>
      )}

      {/* DESIGN.md §6: a ~220px right margin column holds the marginalia at 1024px
          and up; below that it moves inline, above the choices. One DOM node does
          both -- the aside sits between transcript and choices, which IS the narrow
          layout, and explicit grid placement lifts it into the margin on wide
          screens while the choices stay under the story in column one.
          The margin column is reserved even while empty (§8): a stage note
          landing mid-turn must never reflow the text being read. */}
      <div className="mt-8 lg:grid lg:grid-cols-[minmax(0,var(--measure-story))_220px] lg:gap-12">
        <div className="max-w-(--measure-story) lg:col-start-1">
          {game.turns.map((turn) => (
            <article key={turn.turn_id} className="mt-8 first:mt-0">
              {turn.user_choice && (
                // The player's choice reads as the narrator's aside, not as UI.
                <p className="mb-4 font-serif text-story italic text-ink-soft">
                  {turn.user_choice}
                </p>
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

        <aside className="mt-8 lg:sticky lg:top-8 lg:col-start-2 lg:row-start-1 lg:mt-0">
          <Marginalia notes={notes} settled={phase === "idle"} />
        </aside>

        {!ended && game.choices.length > 0 && (
          <div className="max-w-(--measure-story) lg:col-start-1">
            <Choices
              choices={game.choices}
              committed={committed}
              busy={busy}
              onCommit={(choice, viaKeyboard) => {
                endingTakesFocus.current = viaKeyboard;
                void submit(choice, game.turn_count + 1);
              }}
            />
          </div>
        )}
      </div>

      {ended && (
        // tabIndex -1 so focus can be placed here but the section never joins the
        // tab order. The ring is suppressed because the reader did not navigate
        // here -- we moved them -- and a 2px rubric outline around the whole
        // ceremony would be a second red on the page besides.
        <section
          ref={endingSection}
          tabIndex={-1}
          className="mt-12 max-w-(--measure-story) focus-visible:outline-none"
        >
          <EndingRule draw={endedThisSession} />
          {game.ending_type && (
            <p className="rubric mt-8">
              {game.ending_type === "progress_100"
                ? "the story reached its ending"
                : "the story closed at its last page"}
            </p>
          )}
          {game.ending_summary && (
            <p className="mt-2 font-serif text-story text-ink">
              {game.ending_summary}
            </p>
          )}
          <Link
            href="/dashboard"
            className="press mt-8 inline-block border border-ink px-6 py-3 font-sans text-body text-ink hover:bg-paper-2"
          >
            Back to your stories
          </Link>
        </section>
      )}

      {/* Narration is premium-only at the gateway, so it is not rendered at all
          below that tier -- no disabled control advertising a tier you lack.
          tierAllows, not tier === "premium": admin outranks premium there too. */}
      {tierAllows(tier, "premium") && lastTurn && (
        <Narration turnId={lastTurn.turn_id} />
      )}
    </>
  );
}
