"use client";

import { useRef, useState } from "react";
import { SquashToggle } from "@/components/motion/SquashToggle";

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
 */
export function Narration({ turnId }: { turnId: string }) {
  const [on, setOn] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [failed, setFailed] = useState(false);
  const audio = useRef<HTMLAudioElement>(null);

  function toggle(next: boolean) {
    setOn(next);
    setFailed(false);
    if (!next) {
      audio.current?.pause();
      setPlaying(false);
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
        setFailed(true);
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
            className="press border border-ink px-4 py-2 font-sans text-body text-ink hover:bg-paper-2"
          >
            {playing ? "Pause" : "Read this page aloud"}
          </button>
          {failed && (
            <span role="alert" className="text-meta text-ink-soft">
              Narration isn&apos;t available for this page. Try again in a moment.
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
              setFailed(true);
              setPlaying(false);
            }}
          />
        </div>
      )}
    </div>
  );
}
