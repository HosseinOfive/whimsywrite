"use client";

import type { StageEvent } from "@/lib/api/stream";

/**
 * The engine's live work, written in the margin the way a scribe annotated
 * (DESIGN.md §8). Copy per graph node; a node with no copy gets no note, because
 * a raw identifier like "character_director" is not something to show a reader.
 *
 * narrative_director's line is not in §8's original three. It is the node that
 * actually writes the page, and the longest wait in a turn (8.4s against 0.8s for
 * the lore in testing), so leaving the margin empty exactly where the reader waits
 * most would be the wrong kind of restraint.
 */
const NOTES: Record<string, string> = {
  world_builder: "consulting the lore…",
  narrative_director: "the narrator takes up the quill…",
  ending_evaluator: "weighing an ending…",
  character_director: "the characters stir…",
};

export type Note = { node: string; done: boolean };

/** Fold stage events into notes: a "start" adds one, an "end" closes it. */
export function applyStage(notes: Note[], stage: StageEvent): Note[] {
  if (!(stage.node in NOTES)) return notes;
  if (stage.phase === "start") {
    if (notes.some((n) => n.node === stage.node)) return notes;
    return [...notes, { node: stage.node, done: false }];
  }
  return notes.map((n) => (n.node === stage.node ? { ...n, done: true } : n));
}

export function Marginalia({ notes, settled }: { notes: Note[]; settled: boolean }) {
  if (notes.length === 0) return null;
  return (
    <ul className="marginalia space-y-2" aria-live="polite">
      {notes.map((note) => (
        <li
          key={note.node}
          // Settled: the turn is over and these are now a record of how the page
          // was written, not a report of work in progress.
          className={settled ? "text-ink-faint" : undefined}
        >
          {NOTES[note.node]}
        </li>
      ))}
    </ul>
  );
}
