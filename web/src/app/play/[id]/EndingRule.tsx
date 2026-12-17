"use client";

import { motion, useReducedMotion } from "motion/react";

/**
 * The ending's one ceremonial moment (DESIGN.md §9): a rubric rule drawn across
 * the page between the final segment and the summary. clip-path is the one
 * property beyond transform and opacity the system allows to animate, because
 * drawing a line is exactly what it describes.
 *
 * `draw` is false when an already-finished story is merely being re-read. Motion
 * is evidence that something changed, and on a reload nothing has: the rule is
 * simply there, fully drawn, as it would be in the book.
 */
export function EndingRule({ draw }: { draw: boolean }) {
  const reduced = useReducedMotion();
  const still = !draw || reduced;

  return (
    <motion.div
      aria-hidden="true"
      className="h-px bg-rubric"
      initial={{ clipPath: still ? "inset(0 0 0 0)" : "inset(0 100% 0 0)" }}
      animate={{ clipPath: "inset(0 0 0 0)" }}
      transition={still ? { duration: 0 } : { duration: 0.8, ease: [0.77, 0, 0.175, 1] }}
    />
  );
}
