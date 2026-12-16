import type { InboxThread } from "@/lib/api-inbox";

/** Meta's standard 24-hour customer-service window. */
export const REPLY_WINDOW_MS = 24 * 60 * 60 * 1000;

/** WhatsApp, Instagram and Messenger DMs have a 24h reply window; X DMs and
 *  Google reviews do not. */
export const META_REPLY_WINDOW_PLATFORMS = new Set([
  "whatsapp",
  "instagram",
  "facebook",
]);

type WindowThread = Pick<
  InboxThread,
  "platform" | "last_inbound_at" | "last_message_at"
>;

export function hasMetaReplyWindow(thread: WindowThread | null): boolean {
  if (!thread) return false;
  return META_REPLY_WINDOW_PLATFORMS.has((thread.platform ?? "").toLowerCase());
}

/** Timestamp the 24h window is measured from: the customer's last inbound
 *  message. `undefined` means an older API payload that lacks the field; fall
 *  back to last_message_at only in that case. */
export function replyWindowBasis(thread: WindowThread | null): string | null {
  if (!thread) return null;
  const basis =
    thread.last_inbound_at !== undefined
      ? thread.last_inbound_at
      : thread.last_message_at;
  return basis || null;
}

/** Exact expiry timestamp, or null when the platform has no 24h window or
 *  there is no timestamp to measure from. */
export function replyWindowExpiresAt(thread: WindowThread | null): Date | null {
  if (!thread || !hasMetaReplyWindow(thread)) return null;
  const basis = replyWindowBasis(thread);
  if (!basis) return null;
  const ts = new Date(basis).getTime();
  if (!Number.isFinite(ts)) return null;
  return new Date(ts + REPLY_WINDOW_MS);
}

export function replyWindowOpen(thread: WindowThread | null): boolean {
  if (!hasMetaReplyWindow(thread)) return true; // no window constraint
  const expires = replyWindowExpiresAt(thread);
  if (!expires) return false; // Meta thread with no inbound message: closed
  return Date.now() < expires.getTime();
}

/** Split threads into active (above the divider) and expired (below it),
 *  preserving the input order inside each bucket. Non-Meta platforms have no
 *  expiry window and stay active. */
export function partitionThreadsByWindow<
  T extends Pick<InboxThread, "platform" | "last_inbound_at" | "last_message_at">,
>(threads: T[]): { active: T[]; expired: T[] } {
  const active: T[] = [];
  const expired: T[] = [];
  for (const thread of threads) {
    if (replyWindowOpen(thread)) active.push(thread);
    else expired.push(thread);
  }
  return { active, expired };
}
