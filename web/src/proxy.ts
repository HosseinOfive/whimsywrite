import { NextResponse, type NextRequest } from "next/server";
import { AUTH_COOKIE } from "@/lib/auth-cookie";

/**
 * UX only, not security: if there's no session cookie at all, redirect before
 * rendering anything (no flash of an empty dashboard). It can't tell whether a
 * cookie is valid. The gateway decides that, and serverApi() turns its 401
 * into the same redirect. Two layers: fast path here, truth at the gateway.
 */
export function proxy(req: NextRequest) {
  if (req.cookies.has(AUTH_COOKIE)) return NextResponse.next();

  const url = req.nextUrl.clone();
  url.search = `?next=${encodeURIComponent(req.nextUrl.pathname + req.nextUrl.search)}`;
  url.pathname = "/login";
  return NextResponse.redirect(url);
}

export const config = {
  // :path* also matches the bare route (/dashboard itself)
  matcher: ["/dashboard/:path*", "/new/:path*", "/play/:path*", "/admin/:path*"],
};