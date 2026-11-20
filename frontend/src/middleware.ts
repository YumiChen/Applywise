import { NextResponse, type NextRequest } from "next/server";

/**
 * Optimistic gate: bounce requests without a session cookie to /login before rendering.
 * The authoritative check happens server-side in the (app) layout and in every backend endpoint.
 */
export function middleware(request: NextRequest) {
  if (!request.cookies.has("aw_session")) {
    const url = request.nextUrl.clone();
    url.pathname = "/login";
    url.search = "";
    return NextResponse.redirect(url);
  }
  return NextResponse.next();
}

export const config = {
  // Everything except public routes, the API proxy, health checks and static assets.
  matcher: ["/((?!login|auth/|api/|healthz|_next/|favicon.ico).+)"],
};
