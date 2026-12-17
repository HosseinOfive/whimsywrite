/**
 * Mirrors TIER_HIERARCHY in gateway/middleware/rbac.py. This is for deciding what
 * to SHOW only: the gateway enforces every tier rule, and require_tier("premium")
 * admits admin too, so a bare `tier === "premium"` check would hide narration from
 * the admin user who is allowed to use it.
 */
const TIER_RANK: Record<string, number> = { free: 0, premium: 1, admin: 2 };

export function tierAllows(userTier: string, required: string): boolean {
  return (TIER_RANK[userTier] ?? 0) >= (TIER_RANK[required] ?? 0);
}
