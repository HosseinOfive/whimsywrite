"use client";

import { motion, useAnimate, useReducedMotion } from "motion/react";

const TRAVEL = 20; // px the thumb moves (track 44 − thumb 20 − 2×2 inset)

/**
 * The audio narration switch, and the only pill in the system (DESIGN.md §6).
 * A native <button role="switch">: Space/Enter, focus and screen-reader state come
 * from the platform instead of being rebuilt in JS.
 */
export function SquashToggle({
  checked,
  onChange,
  label,
}: {
  checked: boolean;
  onChange: (next: boolean) => void;
  label: string;
}) {
  const [thumb, animate] = useAnimate();
  const reduced = useReducedMotion();

  function toggle() {
    const next = !checked;
    onChange(next);
    if (reduced) return;
    // Squash anchored on the side it lands on, so it reads as hitting the wall.
    // Set through animate() rather than by writing thumb.current.style: Motion owns
    // this element's style, and a direct mutation races its own next commit.
    // Its own zero-duration call, because `times` below describes 4 keyframes and
    // a one-shot string value would not match that length.
    animate(thumb.current, { transformOrigin: next ? "right center" : "left center" }, { duration: 0 });
    animate(
      thumb.current,
      { scaleX: [1, 1.3, 0.88, 1], scaleY: [1, 0.85, 1.1, 1] }, // stretch in flight, squash on landing
      { duration: 0.42, times: [0, 0.3, 0.65, 1], ease: "easeOut" },
    );
  }

  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      onClick={toggle}
      className="tap inline-flex items-center gap-3 font-sans text-body"
    >
      <span
        className={`relative inline-block h-6 w-11 rounded-pill border transition-colors duration-(--dur-quick) ${
          checked ? "border-ink bg-ink" : "border-rule bg-paper-2"
        }`}
      >
        <motion.span
          ref={thumb}
          // Position follows state (also handles initial render and outside changes);
          // the squash above is an extra flourish only on user toggles.
          animate={{ x: checked ? TRAVEL : 0 }}
          initial={false}
          transition={reduced ? { duration: 0 } : { type: "spring", duration: 0.4, bounce: 0.15 }}
          className="absolute top-0.5 left-0.5 size-[18px] rounded-pill bg-paper"        />
      </span>
      {label}
    </button>
  );
}