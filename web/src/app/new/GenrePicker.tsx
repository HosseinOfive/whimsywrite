"use client";

import type { Genre } from "@/lib/api/types";

/** "Horror is a premium genre." -- name the reason, never just a padlock (DESIGN.md §10). */
function lockReason(genre: Genre): string {
  const name = genre.name.charAt(0).toUpperCase() + genre.name.slice(1);
  const article = /^[aeiou]/i.test(genre.tier_required) ? "an" : "a";
  return `${name} is ${article} ${genre.tier_required} genre.`;
}

/**
 * Native radios in a fieldset: arrow-key navigation, a single tab stop and the
 * group's accessible name all come from the platform. They are sr-only because a
 * radio is a circle and this system has no round corners (DESIGN.md §6); the ▸/■
 * marker replaces the dot, so selection is never signalled by colour alone (§11).
 * The ring is drawn by the row via has-[:focus-visible], since the input it
 * belongs to is invisible.
 *
 * Selection is marked in ink, not rubric. The rubric fill on a story choice means
 * committed and paid for; a genre can be changed until submit, so it has not
 * earned the red. That also leaves the page's one rubric use for an error note.
 *
 * A locked row keeps its name in ink-soft, not ink-faint. §3 draws the line
 * between *inert* (transient, nothing left to read -- the non-chosen choices
 * after a commit) and *unavailable with a reason*: this row carries a sentence
 * saying why it is locked, and text the reader must read is never ink-faint.
 * It reads as unavailable from the missing marker and that sentence.
 */
export function GenrePicker({
  genres,
  selected,
  onSelect,
}: {
  genres: Genre[];
  selected: string | null;
  onSelect: (id: string) => void;
}) {
  return (
    <fieldset>
      <legend className="rubric">Genre</legend>
      <ul className="mt-2 border-t border-rule">
        {genres.map((genre) => {
          const isSelected = genre.id === selected;
          return (
            <li key={genre.id} className="border-b border-rule">
              <label
                className={`flex min-h-11 gap-3 px-3 py-3 transition-colors duration-(--dur-quick) has-[:focus-visible]:[outline:2px_solid_var(--rubric)] has-[:focus-visible]:outline-offset-2 ${
                  genre.locked
                    ? "cursor-not-allowed"
                    : isSelected
                      ? "cursor-pointer bg-paper-2"
                      : "cursor-pointer"
                }`}
              >
                <input
                  type="radio"
                  name="genre_id"
                  value={genre.id}
                  checked={isSelected}
                  disabled={genre.locked}
                  onChange={() => onSelect(genre.id)}
                  className="sr-only"
                />
                <span aria-hidden="true" className="w-4 shrink-0 font-serif text-story text-ink">
                  {genre.locked ? "" : isSelected ? "■" : "▸"}
                </span>
                <span className="min-w-0">
                  <span
                    className={`block font-serif text-story ${
                      genre.locked ? "text-ink-soft" : isSelected ? "text-ink" : "text-ink-soft"
                    }`}
                  >
                    {genre.name}
                  </span>
                  <span className="mt-1 block text-meta text-ink-soft">
                    {genre.locked ? lockReason(genre) : genre.description}
                  </span>
                </span>
              </label>
            </li>
          );
        })}
      </ul>
    </fieldset>
  );
}
