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
