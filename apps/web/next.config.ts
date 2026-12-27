import type { NextConfig } from "next";
// v11 moved the build-time wrapper to the /config subpath export.
import { withSentryConfig } from "@sentry/nextjs/config";

const nextConfig: NextConfig = {
  output: "standalone",
  poweredByHeader: false,
  reactStrictMode: true,
  // Hide the Next.js dev-tools badge (the round "N" in the corner) so dev
  // captures match the production UI. Dev-only; no effect on a build.
  devIndicators: false,
  experimental: {
    agentUpgrade: "security",
  },
  // The dev server rejects requests whose Origin is not on this list, and it
  // answers a blocked HMR websocket upgrade with 503. Facebook Login needs an
  // HTTPS origin, so local Meta testing goes through a tunnel — ngrok was
  // replaced by permanent cloudflared hostnames (see services/api/.env).
  // Dev-only: has no effect on `next build` / `next start`.
  allowedDevOrigins: ["dev-web.sayvors.com", "*.ngrok-free.app", "*.ngrok-free.dev"],
  // Same-origin /api/* proxy to the FastAPI backend. Lets the SPA point
  // NEXT_PUBLIC_API_URL at the PAGE origin (e.g. the ngrok HTTPS tunnel used
  // for Meta Embedded Signup testing) so auth + csrf_token cookies are set on
  // the page's own origin — cross-origin cookie jars can't be read by
  // document.cookie, which silently breaks CSRF double-submit (403 on POSTs).
  // Dormant in production: the SPA calls the API by absolute URL there.
  async rewrites() {
    return [
      {
        source: "/api/:path*",
        destination: "http://localhost:8000/api/:path*",
      },
      {
        // Same-origin proxy for uploaded avatars/covers when the browser is
        // on an https dev tunnel: the API's own origin is http://localhost,
        // which the page would otherwise block as mixed content.
        source: "/media-files/:path*",
        destination: "http://localhost:8000/media-files/:path*",
      },
    ];
  },
  images: {
    formats: ["image/avif", "image/webp"],
    minimumCacheTTL: 60 * 60 * 24 * 30,
    remotePatterns: [
      { protocol: "http", hostname: "localhost" },
      { protocol: "https", hostname: "localhost" },
      { protocol: "https", hostname: "**.sayvors.com" },
      { protocol: "https", hostname: "**.googleusercontent.com" },
      { protocol: "https", hostname: "**.ggpht.com" },
      { protocol: "https", hostname: "**.amazonaws.com" },
      { protocol: "https", hostname: "**.storage.googleapis.com" },
      { protocol: "https", hostname: "**.googleapis.com" },
      // Google serves some Business Profile photos from Wikimedia.
      { protocol: "https", hostname: "**.wikimedia.org" },
      { protocol: "https", hostname: "**.wikipedia.org" },
      { protocol: "https", hostname: "**.ggpht.com" },
      // Meta's media CDN.
      { protocol: "https", hostname: "**.fbcdn.net" },
      { protocol: "https", hostname: "**.cdninstagram.com" },
    ],
  },
  async headers() {
    // Pages whose URL can carry a bearer token (reset, email verification,
    // invite): never let it leak through Referer, and never cache the page.
    const tokenRoutes = [
      "/reset-password",
      "/forgot-password",
      "/verify-email",
      "/verify-otp",
      "/invite/(.*)",
      "/review/(.*)",
    ];
    return [
      ...tokenRoutes.map((source) => ({
        source,
        headers: [
          { key: "Referrer-Policy", value: "no-referrer" },
          { key: "Cache-Control", value: "no-store" },
        ],
      })),
      {
        source: "/(.*)",
        headers: [
          { key: "X-DNS-Prefetch-Control", value: "on" },
          // same-origin-allow-popups (not same-origin): Google Sign-In opens a
          // cross-origin popup that must keep window.opener to postMessage the
          // ID token back. same-origin severs the opener -> blank popup, no
          // callback, no server request.
          { key: "Cross-Origin-Opener-Policy", value: "same-origin-allow-popups" },
          { key: "Cross-Origin-Embedder-Policy", value: "credentialless" },
        ],
      },
      {
        source: "/api/(.*)",
        headers: [
          { key: "Cache-Control", value: "no-store, no-cache, must-revalidate" },
          { key: "Pragma", value: "no-cache" },
        ],
      },
    ];
  },
};

export default withSentryConfig(nextConfig, {
  // Sourcemaps let GlitchTip show real code frames instead of minified bundles.
  // Upload them with `npx @sentry/cli sourcemaps upload` so production stack
  // traces are readable.
  silent: !process.env.NEXT_PUBLIC_GLITCHTIP_DSN,
  widenClientFileUpload: true,
});
