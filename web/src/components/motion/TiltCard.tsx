"use client";

import { useRef } from "react";
import { motion, useSpring } from "motion/react";
import { SPRING_TILT, clamp, useRichMotion } from "@/lib/motion";

const MAX_TILT = 3;    // degrees, DESIGN.md §8
const GAIN = 6;        // degrees per (px/ms) of horizontal pointer speed
const SETTLE_MS = 90;  // no movement for this long = target back to upright

/**
 * Leans in the direction the pointer is moving, proportional to SPEED, not position:
 * a still cursor over the card means an upright card. Dashboard volumes only.
 */
export function TiltCard({ children, className = "" }: { children: React.ReactNode; className?: string }) {
  const rich = useRichMotion();
  const rotate = useSpring(0, SPRING_TILT);
  const last = useRef<{ x: number; t: number } | null>(null);
  const settle = useRef<ReturnType<typeof setTimeout>>(undefined);

  function onPointerMove(e: React.PointerEvent) {
    if (!rich) return;
    const now = e.timeStamp;
    if (last.current) {
      const dt = Math.max(now - last.current.t, 1);
      const vx = (e.clientX - last.current.x) / dt; // px per ms
      rotate.set(clamp(vx * GAIN, -MAX_TILT, MAX_TILT));
    }
    last.current = { x: e.clientX, t: now };
    clearTimeout(settle.current);
    settle.current = setTimeout(() => rotate.set(0), SETTLE_MS);
  }

  function onPointerLeave() {
    last.current = null;
    rotate.set(0);
  }

  return (
    <motion.div style={{ rotate }} onPointerMove={onPointerMove} onPointerLeave={onPointerLeave} className={className}>
      {children}
    </motion.div>
  );
}