"use client";

import { useSyncExternalStore } from "react";
import { useReducedMotion } from "motion/react";

// Springs from DESIGN.md §9. Physics form (stiffness/damping) because these drive
// useSpring motion values, which follow a moving target rather than play once.
export const SPRING_MAGNETIC = { stiffness: 260, damping: 20, mass: 0.6 };
export const SPRING_TILT = { stiffness: 220, damping: 18, mass: 0.8 };

const FINE_POINTER = "(hover: hover) and (pointer: fine)";

function subscribe(onChange: () => void) {
  const mq = window.matchMedia(FINE_POINTER);
  mq.addEventListener("change", onChange);
  return () => mq.removeEventListener("change", onChange);
}

/**
 * True only for a real mouse/trackpad AND no reduced-motion preference.
 * useSyncExternalStore: server snapshot is `false`, so SSR renders the calm
 * version and the effect switches on after hydration, with no mismatch.
 * It also updates live when a 2-in-1 laptop detaches its keyboard.
 */
export function useRichMotion(): boolean {
  const fine = useSyncExternalStore(
    subscribe,
    () => window.matchMedia(FINE_POINTER).matches,
    () => false,
  );
  const reduced = useReducedMotion();
  return fine && !reduced;
}

export const clamp = (v: number, min: number, max: number) => Math.min(max, Math.max(min, v));