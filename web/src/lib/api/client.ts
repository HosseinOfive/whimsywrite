import { ApiError } from "./errors";

type Init = Omit<RequestInit, "body"> & { json?: unknown };

/**
 * Browser-side call through the /api rewrite. Same origin, so the httpOnly
 * cookie rides along automatically; nothing here ever touches the token.
 */
export async function api<T>(path: string, { json, headers, ...init }: Init = {}): Promise<T> {
  const res = await fetch(`/api${path}`, {
    ...init,
    headers: { ...(json !== undefined && { "content-type": "application/json" }), ...headers },
    body: json !== undefined ? JSON.stringify(json) : undefined,
  });
  if (res.status === 204) return undefined as T;
  const body = await res.json().catch(() => null);
  if (!res.ok) throw new ApiError(res.status, body?.detail ?? body);
  return body as T;
}