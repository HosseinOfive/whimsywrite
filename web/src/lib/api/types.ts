import type { components } from "./schema";

// Names for the generated shapes, so UI code imports `GameSummary`, not a
// components["schemas"][...] lookup. Regenerate schema.d.ts (npm run api:types)
// after any backend response change; these aliases then fail loudly if a field goes.
type S = components["schemas"];
export type GameDetail = S["GameDetail"];
export type GameSummary = S["GameSummary"];
export type GameCreated = S["GameCreated"];
export type TurnEntry = S["TurnEntry"];
export type Genre = S["Genre"];
export type TurnResult = S["TurnResult"];
export type CurrentUserPublic = S["CurrentUserPublic"];
export type LoreUpload = S["LoreUpload"];
export type LoreUploaded = S["LoreUploaded"];

// --- Spend-cap refusals (503) ---
//
// These have no generated type: FastAPI raises them as HTTPException with a dict
// `detail`, so they are not in any response_model and `npm run api:types` cannot
// see them. Declared by hand HERE rather than inline at the call sites, because
// `detail` is now a UNION the client discriminates on SHAPE -- an object is a
// cap refusal, a string is an ordinary failure -- and a shape check scattered
// through components is how two of them end up disagreeing.
//
// If these ever gain a response_model, delete these and use the generated names.

/**
 * The day's allowance is spent. `resets_at` is ISO-8601 UTC.
 *
 * Optional, because the copy must not promise a time nothing supports: the
 * gateway always sends one, but a refusal with a missing or unparseable
 * timestamp should degrade to "narration returns tomorrow" rather than render
 * "Invalid Date" at the reader.
 */
export type CapReachedDetail = {
  error: "daily_turn_cap" | "daily_narration_cap";
  resets_at?: string;
};

/** Redis could not be reached, so the cap could not be enforced; fail closed. */
export type CapUnavailableDetail = {
  error: "turns_unavailable" | "narration_unavailable";
};

export type SpendCapDetail = CapReachedDetail | CapUnavailableDetail;

/** Narrow an ApiError's `detail` to a cap refusal, or null if it is not one. */
export function spendCapDetail(detail: unknown): SpendCapDetail | null {
  if (typeof detail !== "object" || detail === null) return null;
  const error = (detail as { error?: unknown }).error;
  if (error === "daily_turn_cap" || error === "daily_narration_cap") {
    const resets = (detail as { resets_at?: unknown }).resets_at;
    return typeof resets === "string" ? { error, resets_at: resets } : { error };
  }
  if (error === "turns_unavailable" || error === "narration_unavailable") {
    return { error };
  }
  return null;
}
