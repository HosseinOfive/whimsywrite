/**
 * Copy that more than one screen says, so it is written once.
 *
 * Only strings that genuinely repeat belong here. Messages specific to one form
 * stay next to that form, where they can be read alongside the branch that
 * triggers them -- a catalogue of every sentence in the app would be harder to
 * review, not easier.
 */

/**
 * The fallback for a request that never reached the gateway: a dropped network,
 * DNS, a container that is down. Every form falls through to it after the error
 * cases it can actually name, so the product name appears in six branches and
 * must read identically in all of them.
 *
 * DESIGN.md §10: say what happened, then what to do.
 */
export const UNREACHABLE = "WhimsyWrite couldn't be reached. Try again in a moment.";

// --- Spend caps ---
//
// Here rather than beside one form because both the story page and the audio
// player say a version of it, and the two must agree: a reader who hits the turn
// cap and the narration cap in one session should not meet two different voices.

/**
 * `resets_at` in the READER's time zone, not UTC.
 *
 * The gateway counts per UTC day because the counter is global and must not
 * shift with a timezone database update. The reader does not care about that:
 * "new turns open at 00:00 UTC" is a puzzle, "at 7:00 pm" is an answer. Undated
 * or unparseable input returns null, and the callers below then say "tomorrow"
 * rather than render "Invalid Date".
 */
export function resetTime(isoUtc: string | undefined): string | null {
  if (!isoUtc) return null;
  const when = new Date(isoUtc);
  if (Number.isNaN(when.getTime())) return null;
  return when.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
}

/**
 * DESIGN.md §10: say what happened, then what to do. The reassurance is the
 * second clause and it is the important one -- the reader's instinct on being
 * refused mid-story is that they have lost the story.
 */
export function dailyTurnCapNote(resetsAt: string | undefined): string {
  const at = resetTime(resetsAt);
  return at
    ? `Today's turns are all used. Your story is saved; new turns open at ${at}.`
    : "Today's turns are all used. Your story is saved; new turns open tomorrow.";
}

export const TURNS_UNAVAILABLE =
  "Turns are paused for a moment. Your story is saved; try again in a few minutes.";

export function dailyNarrationCapNote(resetsAt: string | undefined): string {
  const at = resetTime(resetsAt);
  return at
    ? `Today's narration is all used. The story is unchanged; narration returns at ${at}.`
    : "Today's narration is all used. The story is unchanged; narration returns tomorrow.";
}

export const NARRATION_UNAVAILABLE =
  "Narration is paused for a moment. The story is unchanged; try again in a few minutes.";
