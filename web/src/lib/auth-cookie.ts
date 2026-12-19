/**
 * The session cookie's name, shared by proxy.ts and lib/api/server.ts.
 *
 * It was a literal in both, which is a desync waiting to happen: proxy.ts decides
 * whether to redirect by its presence, server.ts forwards it to the gateway, and
 * a typo in either one is a silent redirect loop rather than an error.
 *
 * Deliberately NOT marked "server-only". proxy.ts runs in Next's proxy runtime,
 * which that guard would reject -- which is the whole reason this lives in its own
 * module instead of being exported from server.ts.
 *
 * The value must match gateway/middleware/auth.py's AUTH_COOKIE. It is a machine
 * identifier, not a display name: changing it signs every existing session out.
 */
export const AUTH_COOKIE = "sf2_token";
