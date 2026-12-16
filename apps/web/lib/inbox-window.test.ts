import { describe, expect, it } from "vitest";

import {
  hasMetaReplyWindow,
  partitionThreadsByWindow,
  replyWindowExpiresAt,
  replyWindowOpen,
} from "./inbox-window";

const HOUR = 60 * 60 * 1000;

function thread(
  platform: string,
  lastInboundAt: string | null | undefined,
  lastMessageAt = new Date().toISOString(),
) {
  return {
    platform,
    last_inbound_at: lastInboundAt,
    last_message_at: lastMessageAt,
  };
}

describe("inbox reply window", () => {
  it("applies the 24h window to WhatsApp, Instagram and Messenger only", () => {
    expect(hasMetaReplyWindow(thread("whatsapp", null))).toBe(true);
    expect(hasMetaReplyWindow(thread("instagram", null))).toBe(true);
    expect(hasMetaReplyWindow(thread("facebook", null))).toBe(true);
    expect(hasMetaReplyWindow(thread("x", null))).toBe(false);
    expect(hasMetaReplyWindow(thread("google_reviews", null))).toBe(false);
  });

  it("measures expiry from the customer's last inbound, not our outbound", () => {
    const old = new Date(Date.now() - 30 * HOUR).toISOString();
    const fresh = new Date(Date.now() - 2 * HOUR).toISOString();
    // Recent outbound does not keep an Instagram/Messenger window open.
    const expired = thread("instagram", old, fresh);
    expect(replyWindowOpen(expired)).toBe(false);
    expect(replyWindowExpiresAt(expired)?.getTime()).toBe(
      new Date(old).getTime() + 24 * HOUR,
    );

    const open = thread("facebook", fresh);
    expect(replyWindowOpen(open)).toBe(true);
  });

  it("treats a Meta thread with no inbound message as closed", () => {
    expect(replyWindowOpen(thread("whatsapp", null))).toBe(false);
    expect(replyWindowOpen(thread("whatsapp", undefined))).toBe(true);
  });

  it("falls back to last_message_at for older API payloads", () => {
    const old = new Date(Date.now() - 30 * HOUR).toISOString();
    expect(replyWindowOpen(thread("whatsapp", undefined, old))).toBe(false);
    expect(replyWindowOpen(thread("whatsapp", undefined))).toBe(true);
  });

  it("never expires platforms without a Meta window", () => {
    const old = new Date(Date.now() - 72 * HOUR).toISOString();
    expect(replyWindowOpen(thread("x", old, old))).toBe(true);
    expect(replyWindowOpen(thread("google_reviews", old, old))).toBe(true);
    expect(replyWindowExpiresAt(thread("x", old, old))).toBeNull();
  });

  it("partitions active above expired while preserving order", () => {
    const old = new Date(Date.now() - 30 * HOUR).toISOString();
    const fresh = new Date(Date.now() - HOUR).toISOString();
    const rows = [
      { ...thread("whatsapp", old), id: "expired-1" },
      { ...thread("whatsapp", fresh), id: "active-1" },
      { ...thread("x", old, old), id: "x-old" },
      { ...thread("instagram", old), id: "expired-2" },
    ];
    const { active, expired } = partitionThreadsByWindow(rows);
    expect(active.map((r) => r.id)).toEqual(["active-1", "x-old"]);
    expect(expired.map((r) => r.id)).toEqual(["expired-1", "expired-2"]);
  });
});
