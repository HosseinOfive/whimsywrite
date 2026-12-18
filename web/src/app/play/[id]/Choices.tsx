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
 *
 * Focus survives the turn. Committing disables every row, which drops focus to
 * <body>, so a keyboard reader used to land at the top of the document and have
 * to tab past the whole header again -- every single turn. We put them back on
 * the first row once the next turn's choices render. The signal for "they were
 * using the keyboard" is :focus-visible on the row at the moment it was
 * activated: the browser already decides that, it is true for Enter and Space,
 * and false for a mouse click, so a mouse user is never yanked anywhere.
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
  onCommit: (choice: string, viaKeyboard: boolean) => void;
}) {
  const rows = useRef<(HTMLButtonElement | null)[]>([]);
  // Set at commit time, consumed when the next set of rows arrives.
  const returnFocus = useRef(false);

  useEffect(() => {
    if (busy || !returnFocus.current) return;
    returnFocus.current = false;
    rows.current[0]?.focus();
    // `choices` is a new array per turn, so this runs once the rows have been
    // replaced. A failed turn re-renders the same choices and also restores,
    // which is what you want: the reader keeps their place to choose again.
  }, [choices, busy]);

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
              onClick={(e) => {
                // One read of the browser's own keyboard-intent answer, used here
                // to decide whether to take focus back, and passed up because the
                // ending has the same question to answer.
                const viaKeyboard = e.currentTarget.matches(":focus-visible");
                returnFocus.current = viaKeyboard;
                onCommit(choice, viaKeyboard);
              }}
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
