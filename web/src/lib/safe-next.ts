const DEFAULT_NEXT = "/dashboard";

/**
 * Open-redirect guard for `?next=`. An attacker controls this value, and after a
 * successful sign-in we hand it to router.replace(), so it must be provably a
 * path on this site.
 *
 * Only a single leading "/" followed by a non-slash, non-backslash character is
 * accepted. That rejects "https://evil.com", "//evil.com" and "/\evil.com": the
 * last two are protocol-relative URLs that browsers resolve off-site, which a
 * naive startsWith("/") check lets straight through.
 *
 * Bouncing back to /login or /register would loop, so those fall back too.
 */
export function safeNext(next?: string | string[]): string {
  const value = Array.isArray(next) ? next[0] : next;
  if (!value || !/^\/[^/\\]/.test(value)) return DEFAULT_NEXT;
  const path = value.split(/[?#]/, 1)[0];
  if (path === "/login" || path === "/register") return DEFAULT_NEXT;
  return value;
}
