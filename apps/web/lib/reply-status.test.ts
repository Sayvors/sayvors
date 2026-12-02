import { describe, expect, it } from "vitest";

import { isReplyLive } from "./reply-status";

describe("isReplyLive", () => {
  it("does not claim a reply for an unanswered review", () => {
    expect(isReplyLive(false, undefined, undefined, undefined)).toBe(false);
  });

  it("keeps reviews answered outside Sayvors marked replied", () => {
    expect(isReplyLive(true, undefined, undefined, undefined)).toBe(true);
  });

  it("does not claim a reply while only a draft exists", () => {
    expect(isReplyLive(true, "draft-1", "pending_approval", undefined)).toBe(false);
    expect(isReplyLive(true, "failed-1", "failed", undefined)).toBe(false);
  });

  it("is replied once the row is posted", () => {
    expect(isReplyLive(true, "reply-1", "posted", undefined)).toBe(true);
  });

  it("stays replied when an older published reply survives a newer draft", () => {
    expect(isReplyLive(true, "draft-2", "pending_approval", "reply-1")).toBe(true);
  });
});
