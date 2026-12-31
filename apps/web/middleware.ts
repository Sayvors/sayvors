import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";
import { SlidingWindowLimiter } from "@/lib/rate-limit";
import { dashboardRedirect } from "@/lib/dashboard-redirects";

// Best-effort flood protection only. The backend owns auth and API limits.
// A spoofed X-Forwarded-For can move the bucket, each replica has its own map,
// and limiter failures allow the request.
const RATE_LIMIT_WINDOW = 60_000;
const PAGE_RATE_LIMIT_MAX = process.env.NODE_ENV === "production" ? 1_800 : 20_000;
const MEDIA_RATE_LIMIT_MAX = process.env.NODE_ENV === "production" ? 3_000 : 30_000;
const RATE_LIMIT_MAX_KEYS = 10_000;
const rateLimiter = new SlidingWindowLimiter(RATE_LIMIT_WINDOW, RATE_LIMIT_MAX_KEYS);

function clientKey(request: NextRequest): string {
  // The leftmost XFF entry is the original client as set by the platform.
  // This is a coarse bucket, not an auth or security decision.
  const forwarded = request.headers.get("x-forwarded-for");
  if (forwarded) {
    const leftmost = forwarded.split(",")[0]?.trim();
    if (leftmost) return leftmost;
  }
  return request.headers.get("x-real-ip")?.trim() || "unknown";
}

export function middleware(request: NextRequest) {
  const pathname = request.nextUrl.pathname;

  // Dashboard IA migration: legacy routes keep working via mapped redirects
  // (new section, tab, view/filter; unknown params preserved). Skip Next's
  // internal data requests and static assets; they never carry these paths.
  if (pathname.startsWith("/dashboard")) {
    const destination = dashboardRedirect(pathname, request.nextUrl.search);
    if (destination) {
      return NextResponse.redirect(new URL(destination, request.url));
    }
  }

  // API routes have their own backend limits; page/RSC and media traffic get
  // separate, generous buckets so one image-heavy page cannot exhaust a
  // conversation's navigation budget.
  if (!pathname.startsWith("/api/")) {
    const isMedia = pathname.startsWith("/media-files/");
    const key = `${isMedia ? "media" : "page"}:${clientKey(request)}`;
    let allowed = true;
    try {
      allowed = rateLimiter.allow(
        key,
        isMedia ? MEDIA_RATE_LIMIT_MAX : PAGE_RATE_LIMIT_MAX,
      );
    } catch {
      allowed = true;
    }
    if (!allowed) {
      return new NextResponse("Too many requests", {
        status: 429,
        headers: { "Retry-After": String(RATE_LIMIT_WINDOW / 1000) },
      });
    }
  }

  // NOTE: no server-side auth gate here on purpose. The session cookies
  // (refresh_token / csrf_token) live on the API origin, which the frontend
  // middleware can never see cross-domain — gating on them would bounce every
  // /dashboard visit to /login. The client-side <AuthGuard> is the real gate.

  const isProd = process.env.NODE_ENV === "production";
  const apiUrl = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

  // SEC-M8: nonce-based CSP. Next.js 16 reads the x-nonce request header
  // and applies it to its own inline bootstrap scripts automatically.
  // 'strict-dynamic' lets scripts loaded by trusted (nonced) scripts run
  // without listing every CDN host — the Meta SDK loaded via a nonced
  // script tag is trusted transitively.
  const nonce = Buffer.from(crypto.randomUUID()).toString("base64");
  const requestHeaders = new Headers(request.headers);
  requestHeaders.set("x-nonce", nonce);

  // Google Identity Services: gsi/client script, sign-in button iframe,
  // and its account/status fetches all live on accounts.google.com.
  const gsi = "https://accounts.google.com";
  // Dev tunnel chain (ngrok -> Next /api rewrite -> API): the proxied Meta SDK
  // bootstrap rewrites its bundle URL to the API's local address
  // (http://localhost:8000 — same destination as next.config.ts rewrites),
  // which neither 'self' (tunnel page origin) nor apiUrl (tunnel origin)
  // covers. Mixed-content is exempt for localhost; only CSP needed the entry.
  // Prod loads the SDK straight from the API host, so no entry there.
  const devSdk = isProd ? "" : " http://localhost:8000";
  // The realtime inbox socket dials ws:// / wss:// — browsers refuse to
  // match an https:// host source against a wss:// URL, so connect-src
  // carries the API host in both spellings.
  const wsApiUrl = apiUrl.replace(/^http/, "ws");
  // Uploaded media (avatars, covers, post photos) is served by the object
  // store, whose host is deployment-specific: S3 virtual-hosted URLs
  // (<bucket>.s3.<region>.amazonaws.com), a custom CDN base
  // (S3_MEDIA_PUBLIC_BASE_URL), or GCS. Local dev serves /media-files/*
  // straight from the API instead. Mirrors the image remotePatterns in
  // next.config.ts — keep the two lists in step. img-src cannot execute
  // script, so a host wildcard here is far cheaper than a broken avatar.
  // `https:` allows any HTTPS image host. Thumbnails can legitimately come
  // from a URL the merchant pasted (a Bing/Unsplash image, a partner CDN)
  // rather than our storage; an allowlist silently rendered those blank.
  // img-src cannot execute script, so a scheme-wide source is cheap here.
  const mediaSrc = [
    apiUrl,
    "https://*.sayvors.com",
    "https://*.amazonaws.com",
    "https://storage.googleapis.com",
    "https://*.googleusercontent.com",
    "https://*.ggpht.com",
    ...(isProd ? [] : ["http://localhost:8000", "http://127.0.0.1:8000"]),
  ].join(" ");
  // Google Maps JS API: the script itself is injected by a nonced script and
  // 'strict-dynamic' trusts it transitively. Tiles, sprite images and
  // geocoding calls are direct subresources, so they need explicit hosts —
  // without these the map loads its shell and then renders blank.
  const maps = "https://maps.googleapis.com https://maps.gstatic.com";
  const scriptSrc = isProd
    ? `'self' 'nonce-${nonce}' 'strict-dynamic' ${apiUrl} ${gsi}${devSdk}`
    : `'self' 'nonce-${nonce}' 'strict-dynamic' 'unsafe-eval' ${apiUrl} ${gsi}${devSdk}`;
  const csp = [
    "default-src 'self'",
    // API host: serves the proxied Meta SDK script (cross-origin script tag).
    `script-src ${scriptSrc}`,
    `style-src 'self' 'unsafe-inline' ${gsi}`,
    // Contact avatars come straight from Meta's CDNs (Instagram profile_pic,
    // Messenger lookaside) — temporary links by design, refreshed weekly.
    // WhatsApp business profile photos are served from pps.whatsapp.net.
    // Uploaded profile media comes from the object store (see mediaSrc).
    `img-src 'self' data: blob: https: ${gsi} ${maps} https://www.gstatic.com https://*.cdninstagram.com https://*.fbcdn.net https://*.fbsbx.com https://*.whatsapp.net ${mediaSrc}`,
    // Video/audio attachments stream from Meta's CDNs and our own media host.
    // Without an explicit media-src they inherit default-src 'self': the
    // thumbnail still shows (img-src allows fbcdn) but the player is blocked.
    `media-src 'self' blob: https://*.fbcdn.net https://*.cdninstagram.com https://*.fbsbx.com https://*.whatsapp.net ${mediaSrc}`,
    "font-src 'self' data:",
    // Meta SDK subresources (graph calls, dialog/popup channel frames)
    // plus the realtime inbox WebSocket (wss:// form of the API host).
    `connect-src 'self' ${apiUrl} ${wsApiUrl} ${gsi} ${maps} https://graph.facebook.com https://connect.facebook.net`,
    `frame-src 'self' ${gsi} https://www.facebook.com https://web.facebook.com`,
    "frame-ancestors 'none'",
  ].join("; ");

  // Next.js 16 extracts the nonce from the Content-Security-Policy header on
  // the request (not just x-nonce) and applies it to its inline bootstrap
  // scripts. Without this on the request, strict-dynamic blocks every inline
  // script and the page renders with dead JS — login/signup never hydrate.
  requestHeaders.set("Content-Security-Policy", csp);

  const response = NextResponse.next({
    request: { headers: requestHeaders },
  });
  response.headers.set("X-Content-Type-Options", "nosniff");
  response.headers.set("X-Frame-Options", "DENY");
  response.headers.set("Referrer-Policy", "strict-origin-when-cross-origin");
  response.headers.set("Permissions-Policy", "camera=(), microphone=(), geolocation=()");
  response.headers.set("Strict-Transport-Security", "max-age=63072000; includeSubDomains; preload");
  response.headers.set("Content-Security-Policy", csp);

  return response;
}

export const config = {
  matcher: ["/((?!api|_next/static|_next/image|favicon.ico).*)", "/api/:path*"],
};
