import { API_BASE } from "@/lib/api-base";
import { apiFetch } from "@/lib/api-rag";

/**
 * Facebook video URLs cannot be played by the browser as they are.
 *
 * `scontent*.fbcdn.net` signs each file for a specific Referer, so the media
 * element gets the poster and then the request is refused — the person sees a
 * broken player and a raw CDN string. The API therefore mints a short-lived,
 * signed URL that streams the bytes through our own origin (see
 * `stream_facebook_video` in services/api/app/modules/channels/meta/router.py).
 *
 * Only Meta's own hosts are proxied; everything else plays directly, so this
 * never becomes the general-purpose egress path for arbitrary media.
 */
const META_MEDIA_SUFFIXES = [
  ".fbcdn.net",
  ".fbcdn.co",
  ".fbsbx.com",
  ".facebook.com",
  ".facebook.net",
  ".fb.me",
];

/** True when `src` must go through the API proxy to be playable. */
export function needsVideoProxy(src: string): boolean {
  let host: string;
  try {
    host = new URL(src).hostname.toLowerCase();
  } catch {
    return false;
  }
  if (host === "localhost" || host === "127.0.0.1") return false;
  return META_MEDIA_SUFFIXES.some((suffix) => host.endsWith(suffix));
}

/**
 * Resolve a playable URL for `src`.
 *
 * Non-Meta hosts and already-proxied URLs are returned unchanged, so this is
 * safe to call on every mount. Failures resolve to the original `src` rather
 * than rejecting: the player's own error state is a better outcome than a
 * silent black box, and it still offers "Watch on Facebook".
 */
export async function resolveVideoSrc(src: string): Promise<string> {
  if (!src || !needsVideoProxy(src)) return src;
  try {
    const out = await apiFetch(
      `/api/v1/meta/facebook/video-url?url=${encodeURIComponent(src)}`,
      {},
      15_000,
    );
    const path = typeof out?.url === "string" ? out.url : "";
    if (!path.startsWith("/api/v1/meta/facebook/video?")) return src;
    return `${API_BASE}${path}`;
  } catch {
    return src;
  }
}
