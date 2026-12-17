"use client";

import { useEffect, useRef, useState } from "react";
import { useReducedMotion } from "motion/react";

const BASE_CPS = 60 / 1000; // 60 chars/s, expressed per ms (~17 ms/char)
const MAX_LAG_MS = 1200;    // never let the reveal fall more than 1.2 s behind the network

// End index of the last complete sentence in s[0..upTo].
function sentenceEnd(s: string, upTo: number): number {
  const m = s.slice(0, upTo).match(/^[\s\S]*[.!?…]["”’)]?(?=\s|$)/);
  return m ? m[0].length : 0;
}

function sentences(s: string): string[] {
  return s.match(/[^.!?…]+[.!?…]+["”’)]?\s*/g) ?? [];
}

/**
 * Reveals `text` at a steady reading pace, independent of how the network chunks it.
 * SSE chunks arrive in bursts; feeding them straight to the DOM makes text lurch.
 *
 * Contract: one instance per turn (key={turn_id}). It owns its reveal state, so text
 * it has already shown never animates again. History and resyncs render with
 * streaming={false} and appear instantly.
 */
export function StreamingText({
  text,
  streaming,
  className = "",
}: {
  text: string;        // everything received so far (grows while streaming)
  streaming: boolean;  // false = complete; reveal the rest
  className?: string;
}) {
  const reduced = useReducedMotion();
  const [shown, setShown] = useState(() => (streaming ? 0 : text.length));
  const pos = useRef(shown);

  // Reduced motion: no typing effect, but don't show half-sentences either.
  const target = reduced && streaming ? sentenceEnd(text, text.length) : text.length;

  useEffect(() => {
    // Reduced motion: nothing animates, so there is no reveal state to drive -- the
    // render derives straight from `target` below. The ref is still levelled up, or
    // turning the preference back off would re-animate text already read.
    if (reduced) {
      pos.current = Math.max(pos.current, target);
      return;
    }
    if (pos.current >= target) return;
    let raf = 0;
    let prev = performance.now();
    const tick = (now: number) => {
      const dt = now - prev;
      prev = now;
      // Adaptive pace: base speed normally; if a big burst arrives, speed up just
      // enough to drain it within MAX_LAG_MS, so the reader is never far behind.
      const backlog = target - pos.current;
      const cps = Math.max(BASE_CPS, backlog / MAX_LAG_MS);
      pos.current = Math.min(target, pos.current + cps * dt);
      setShown(Math.floor(pos.current));
      if (pos.current < target) raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [target, reduced]);

  // Under reduced motion the count comes from `target`, not state: that keeps the
  // effect free of setState, and Math.max means a mid-reveal preference change can
  // only ever move the reveal forward.
  const revealed = reduced ? Math.max(shown, target) : shown;

  // Screen readers get whole sentences, appended one by one (not every character).
  const spoken = sentences(text.slice(0, sentenceEnd(text, streaming ? revealed : text.length)));

  return (
    <>
      <p className={className} aria-hidden="true">
        {text.slice(0, revealed)}
      </p>
      <span className="sr-only" aria-live="polite">
        {spoken.map((s, i) => (
          <span key={i}>{s}</span>
        ))}
      </span>
    </>
  );
}