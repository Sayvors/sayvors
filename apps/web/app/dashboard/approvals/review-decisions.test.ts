import { describe, expect, it } from "vitest";
import { buildReviewDecisions } from "./review-decisions";

const channels = [{ id: "ch-1", display_name: "Riyadh Branch" }];

const insight = (overrides: Record<string, unknown> = {}) => ({
  id: "ins-1",
  review_id: "rev-1",
  channel_id: "ch-1",
  rating: 4,
  reviewer_name: "Nouf",
  review_text: "Great coffee",
  created_at: "2026-12-28T10:00:00Z",
  meaning: { needs_human: true },
  ...overrides,
});

const reply = (overrides: Record<string, unknown> = {}) => ({
  id: "rep-1",
  review_id: "rev-1",
  channel_id: "ch-1",
  reply_text: "Thank you!",
  created_at: "2026-12-28T10:05:00Z",
  status: "pending_approval",
  ...overrides,
});

describe("buildReviewDecisions", () => {
  it("excludes reviews that already have a posted reply even when needs_human is stale", () => {
    const result = buildReviewDecisions({
      channels,
      insights: [insight()],
      replies: [reply({ status: "posted" })],
    });
    expect(result).toEqual([]);
  });

  it("shows one actionable card for a pending draft and no low-confidence duplicate", () => {
    const result = buildReviewDecisions({
      channels,
      insights: [insight()],
      replies: [reply()],
    });
    expect(result).toHaveLength(1);
    expect(result[0].draft?.id).toBe("rep-1");
    expect(result[0].needs_human).toBe(false);
    expect(result[0].branch).toBe("Riyadh Branch");
  });

  it("prefers a pending draft over a failed draft for the same review", () => {
    const result = buildReviewDecisions({
      channels,
      insights: [],
      replies: [
        reply({ id: "failed-1", status: "failed", created_at: "2026-12-28T10:06:00Z" }),
        reply({ id: "pending-1", status: "pending_approval", created_at: "2026-12-28T10:05:00Z" }),
      ],
    });
    expect(result).toHaveLength(1);
    expect(result[0].draft?.id).toBe("pending-1");
    expect(result[0].failed).toBe(false);
  });

  it("surfaces failed drafts as retryable and low-confidence insights without replies", () => {
    const result = buildReviewDecisions({
      channels,
      insights: [insight({ id: "ins-2", review_id: "rev-2", created_at: "2026-12-28T09:00:00Z" })],
      replies: [reply({ id: "failed-1", status: "failed" })],
    });
    expect(result.map((r) => [r.review_id, r.failed, r.needs_human])).toEqual([
      ["rev-1", true, false],
      ["rev-2", false, true],
    ]);
  });

  it("excludes skipped, removed, and non-needs-human insights", () => {
    const result = buildReviewDecisions({
      channels,
      insights: [
        insight({ id: "a", review_id: "rev-a", skipped: true }),
        insight({ id: "b", review_id: "rev-b", removed_at: "2026-12-29T00:00:00Z" }),
        insight({ id: "c", review_id: "rev-c", meaning: { needs_human: false } }),
      ],
      replies: [],
    });
    expect(result).toEqual([]);
  });

  it("uses reply review context when the insight is beyond the 200-row cap", () => {
    const result = buildReviewDecisions({
      channels,
      insights: [],
      replies: [
        reply({
          id: "failed-99",
          status: "failed",
          rating: 2,
          review_text: "Coffee was cold",
          reviewer_name: "Nouf",
          review_url: "https://maps.google.com/?cid=99",
          error: "Google rejected the reply",
        }),
      ],
    });
    expect(result).toHaveLength(1);
    expect(result[0]).toMatchObject({
      rating: 2,
      review_text: "Coffee was cold",
      reviewer_name: "Nouf",
      review_url: "https://maps.google.com/?cid=99",
      error: "Google rejected the reply",
      failed: true,
    });
  });

  it("sorts newest first", () => {
    const result = buildReviewDecisions({
      channels,
      insights: [
        insight({ id: "old", review_id: "rev-old", created_at: "2026-12-27T10:00:00Z" }),
        insight({ id: "new", review_id: "rev-new", created_at: "2026-12-29T10:00:00Z" }),
      ],
      replies: [],
    });
    expect(result.map((r) => r.review_id)).toEqual(["rev-new", "rev-old"]);
  });
});
