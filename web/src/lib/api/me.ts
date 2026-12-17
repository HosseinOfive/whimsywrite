import "server-only";
import { cache } from "react";
import { serverApi } from "./server";
import type { CurrentUserPublic } from "./types";

/**
 * The signed-in user's claims, deduplicated per render.
 *
 * AppHeader needs the tier to decide whether to show the admin link, and some
 * pages need it too. React's cache() collapses those into one request as long as
 * they pass the same returnTo -- which is why AppHeader takes one rather than
 * hard-coding "/dashboard".
 *
 * The call is cheap by design: /auth/me answers from the JWT and reads no table.
 */
export const getCurrentUser = cache(
  (returnTo: string): Promise<CurrentUserPublic> => serverApi<CurrentUserPublic>("/auth/me", returnTo),
);
