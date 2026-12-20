"use client";

import { useRef, useState } from "react";
import { SquashToggle } from "@/components/motion/SquashToggle";
import { api } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { spendCapDetail } from "@/lib/api/types";
import { dailyNarrationCapNote, NARRATION_UNAVAILABLE } from "@/lib/copy";

/** The page-specific fallback: kept here, not in copy.ts, because only this
 *  component says it -- copy.ts is for sentences that genuinely repeat. */
const NARRATION_UNAVAILABLE_GENERIC =
  "Narration isn't available for this page. Try again in a moment.";

/**
 * Premium narration. The route is GET /narrate/{turn_id}, which returns an mp3
 * and is gated by require_tier("premium"), so this is only ever rendered for a
 * premium reader -- a free one sees nothing at all, not a disabled toggle.
 *
 * The transport is a plain <audio> with no controls, driven by our own square
 * button: the browser's native control bar is a rounded pill-and-slider widget,
 * and this system has no round corners outside the toggle's track (§6).
 *
 * Audio is fetched through /api, so the httpOnly cookie authenticates it the same
 * way every other call is authenticated.
 *
 * WHY THE ERROR PATH MAKES A SECOND REQUEST. An <audio> element's `error` event
 * carries no HTTP status -- the browser will not tell us whether the mp3 was 503
 * because a daily cap is spent or because audio-tools is down, and those deserve
 * different sentences. So on failure, and only on failure, we re-request the same
 * URL with the ordinary JSON client to read the status and detail. A cap refusal
 * is free to repeat (it spends nothing, by construction), and anything already
 * generated is a cache hit, so the extra request costs nothing in either case.
 *
 * The alternative -- fetching the mp3 as a blob up front so the status is always
 * visible -- would mean downloading the whole file before a single word plays.
 * Paying that on every success to improve a message on failure is the wrong
 * trade for a reader who is listening to a story.
 */
export function Narration({ turnId }: { turnId: string }) {
  const [on, setOn] = useState(false);
  const [playing, setPlaying] = useState(false);
  // The sentence to show, or null. Replaces the old boolean: the reason matters
  // now, and a boolean could only ever say "something went wrong" -- which
  // DESIGN.md §10 rules out as a message anyway.
  const [failure, setFailure] = useState<string | null>(null);
  const audio = useRef<HTMLAudioElement>(null);

  function toggle(next: boolean) {
    setOn(next);
    setFailure(null);
    if (!next) {
      audio.current?.pause();
      setPlaying(false);
    }
  }

  /** Ask the gateway why the audio would not load, then say so in its own terms. */
  async function explainFailure() {
    setFailure(NARRATION_UNAVAILABLE_GENERIC);
    try {
      await api(`/narrate/${turnId}`);
    } catch (err) {
      const cap =
        err instanceof ApiError && err.status === 503
          ? spendCapDetail(err.detail)
          : null;
      if (cap?.error === "daily_narration_cap") {
        setFailure(
          dailyNarrationCapNote("resets_at" in cap ? cap.resets_at : undefined),
        );
      } else if (cap?.error === "narration_unavailable") {
        setFailure(NARRATION_UNAVAILABLE);
      }
      // Anything else keeps the generic sentence already set above.
    }
  }

  async function playPause() {
    const el = audio.current;
    if (!el) return;
    if (el.paused) {
      try {
        // The click is the user gesture autoplay policies require, so this is the
        // only place playback may start.
        await el.play();
        setPlaying(true);
      } catch {
        // play() itself was refused (autoplay policy, a decoding failure): the
        // file is not the problem, so do not go asking the gateway about it.
        setFailure(NARRATION_UNAVAILABLE_GENERIC);
      }
    } else {
      el.pause();
      setPlaying(false);
    }
  }

  return (
    <div className="mt-8 border-t border-rule pt-4">
      <SquashToggle checked={on} onChange={toggle} label="Narration" />
      {on && (
        <div className="mt-3 flex items-baseline gap-4">
          <button
            type="button"
            onClick={playPause}
            className="press border border-ink px-6 py-3 font-sans text-body text-ink hover:bg-paper-2"
          >
            {playing ? "Pause" : "Read this page aloud"}
          </button>
          {failure && (
            <span role="alert" className="text-meta text-ink-soft">
              {failure}
            </span>
          )}
          {/* key: a new turn is a new recording, so the element is replaced
              rather than asked to swap its source mid-playback. */}
          <audio
            key={turnId}
            ref={audio}
            src={`/api/narrate/${turnId}`}
            preload="none"
            onEnded={() => setPlaying(false)}
            onError={() => {
              setPlaying(false);
              void explainFailure();
            }}
          />
        </div>
      )}
    </div>
  );
}
