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
