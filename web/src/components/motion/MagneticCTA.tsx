"use client";

import Link from "next/link";
import { useRef } from "react";
import { motion, useSpring } from "motion/react";
import { SPRING_MAGNETIC, clamp, useRichMotion } from "@/lib/motion";

const MAX_PULL_X = 6; // px; the label has 24px of side padding to move in
const MAX_PULL_Y = 3; // px; only 12px top/bottom, so keep vertical travel small
const STRENGTH = 0.2; // fraction of the cursor's offset from centre

/**
 * The landing page's single rubric action. The button stays put (a stable target);
 * only its label is drawn toward the cursor.
 */
export function MagneticCTA({ href, children }: { href: string; children: React.ReactNode }) {
  const ref = useRef<HTMLAnchorElement>(null);
  const rich = useRichMotion();
  const x = useSpring(0, SPRING_MAGNETIC);
  const y = useSpring(0, SPRING_MAGNETIC);

  function onPointerMove(e: React.PointerEvent) {
    if (!rich || !ref.current) return;
    const r = ref.current.getBoundingClientRect();
    x.set(clamp((e.clientX - (r.left + r.width / 2)) * STRENGTH, -MAX_PULL_X, MAX_PULL_X));
    y.set(clamp((e.clientY - (r.top + r.height / 2)) * STRENGTH, -MAX_PULL_Y, MAX_PULL_Y));
  }

  function release() {
    x.set(0);
    y.set(0);
  }

  return (
    <span className="-m-6 inline-block p-6" onPointerMove={onPointerMove} onPointerLeave={release}>
      <Link
        ref={ref}
        href={href}
        // overflow-hidden: a guard so the label can never be drawn outside its button
        className="press inline-block overflow-hidden bg-rubric px-6 py-3 font-sans text-body text-paper"
      >
        <motion.span style={{ x, y }} className="inline-block">
          {children}
        </motion.span>
      </Link>
    </span>
  );
}