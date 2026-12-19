import "server-only";
import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import { AUTH_COOKIE } from "@/lib/auth-cookie";
import { ApiError } from "./errors";

// Server-to-server: Next talks to the gateway directly, not through its own rewrite.
// Read at request time, so (unlike rewrites) it can differ per environment without a rebuild.
const API_ORIGIN = process.env.API_ORIGIN ?? "http://localhost:8000";

/**
 * For server components. Forwards the visitor's cookie to the gateway.
 * A 401 (missing OR expired token) redirects to /login and comes back here afterwards.
 */
export async function serverApi<T>(path: string, returnTo: string): Promise<T> {
  const token = (await cookies()).get(AUTH_COOKIE)?.value;
  const res = await fetch(`${API_ORIGIN}${path}`, {
    headers: token ? { cookie: `${AUTH_COOKIE}=${token}` } : {},
    cache: "no-store", // per-user data: never cache across visitors
  });
  if (res.status === 401) redirect(`/login?next=${encodeURIComponent(returnTo)}`);
  const body = await res.json().catch(() => null);
  if (!res.ok) throw new ApiError(res.status, body?.detail ?? body);
  return body as T;
}