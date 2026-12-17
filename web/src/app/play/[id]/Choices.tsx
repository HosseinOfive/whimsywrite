"use client";

import { useEffect, useRef } from "react";

/**
 * The turn's options (DESIGN.md §8). Real <button>s, so Enter and Space commit
 * through the platform rather than a hand-rolled key handler.
 *
 * 1/2/3 move focus to a row; the rubric focus ring IS the selection, which is
 * what §3 means by "the choice being committed, or the focus ring while
 * navigating by keyboard" -- there is never a second red on the page.
 *
 * No magnetic pull and no tilt: these are pressed every turn, and the frequency
 * rule gives the most frequent action the least motion.
 */
export function Choices({
  choices,
  committed,
  busy,
  onCommit,
}: {
  choices: string[];
  committed: string | null; // the row being submitted right now
  busy: boolean;
  onCommit: (choice: string) => void;
}) {
  const rows = useRef<(HTMLButtonElement | null)[]>([]);

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      // Never steal a digit someone is typing into a field.
      const el = e.target as HTMLElement | null;
      if (el && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName))) return;
      const index = Number(e.key) - 1;
      if (!Number.isInteger(index) || index < 0 || index >= choices.length) return;
      e.preventDefault();
      rows.current[index]?.focus();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [choices.length]);

  return (
    <ol className="mt-8 border-t border-rule">
      {choices.map((choice, i) => {
        const isCommitted = committed === choice;
        const inert = busy && !isCommitted;
        return (
          <li key={choice} className="border-b border-rule">
            <button
              ref={(el) => {
                rows.current[i] = el;
              }}
              type="button"
              disabled={busy}
              onClick={() => onCommit(choice)}
              className={`press-soft flex min-h-11 w-full items-baseline gap-3 px-3 py-3 text-left font-serif text-story transition-colors duration-(--dur-quick) disabled:cursor-not-allowed ${
                isCommitted
                  ? "bg-rubric text-paper" // the screen's one rubric use while it commits
                  : // Inert in §3's sense: the turn is decided, so these rows hold
                    // nothing left to read. That is the state ink-faint is for --
                    // unlike a locked genre, which keeps ink-soft because it still
                    // carries a sentence explaining itself.
                    inert
                    ? "text-ink-faint"
                    : "text-ink-soft hover:text-ink"
              }`}
            >
              {/* The marker changes with the state, so colour is never the only
                  signal that this is the choice that was taken (§11). */}
              <span aria-hidden="true" className="w-4 shrink-0">
                {isCommitted ? "■" : "▸"}
              </span>
              <span>{choice}</span>
            </button>
          </li>
        );
      })}
    </ol>
  );
}
