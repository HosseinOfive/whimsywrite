import type { components } from "./schema";

type S = components["schemas"];
export type GameDetail = S["GameDetail"];
export type GameSummary = S["GameSummary"];
export type TurnEntry = S["TurnEntry"];