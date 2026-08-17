import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";

export function proxy(request: NextRequest) {
  const hasToken = request.cookies.has("rag_token");
  const { pathname } = request.nextUrl;

  if (pathname === "/") {
    return NextResponse.redirect(new URL(hasToken ? "/orgs" : "/login", request.url));
  }

  if (pathname === "/admin") {
    return hasToken
      ? NextResponse.redirect(new URL("/admin/orgs", request.url))
      : NextResponse.next();
  }

  if (pathname.startsWith("/admin/") && !hasToken) {
    const adminLogin = new URL("/admin", request.url);
    adminLogin.searchParams.set("next", pathname);
    return NextResponse.redirect(adminLogin);
  }

  if ((pathname.startsWith("/orgs") || pathname === "/reset-password") && !hasToken) {
    const loginUrl = new URL("/login", request.url);
    loginUrl.searchParams.set("next", pathname);
    return NextResponse.redirect(loginUrl);
  }

  if (pathname === "/login" && hasToken) {
    return NextResponse.redirect(new URL("/orgs", request.url));
  }

  return NextResponse.next();
}

export const config = {
  matcher: ["/", "/orgs/:path*", "/admin", "/admin/:path*", "/login", "/reset-password"],
};
