import { describe, expect, it } from "vitest";
import ar from "@/lib/i18n/ar";
import en from "@/lib/i18n/en";
import { basisLabel, periodCutoff, reviewsInWindow } from "./intelligence-window";

const NOW = new Date("2026-12-31T12:00:00Z");
const rows = [
  { id: "old", createdAt: "2026-11-01T10:00:00Z" },
  { id: "edge", createdAt: "2026-12-24T12:00:00Z" },
  { id: "new", createdAt: "2026-12-30T10:00:00Z" },
  { id: "unknown", createdAt: "" },
];

describe("reviewsInWindow", () => {
  it("computes an inclusive cutoff for the selected period", () => {
    expect(periodCutoff(7, NOW)).toBe(Date.parse("2026-12-24T12:00:00Z"));
    expect(periodCutoff(0, NOW)).toBeNull();
  });

  it("keeps only reviews inside the window, preserving unparseable dates", () => {
    expect(reviewsInWindow(rows, 7, NOW).map((r) => r.id)).toEqual([
      "edge",
      "new",
      "unknown",
    ]);
  });

  it("returns all reviews for an all-time window", () => {
    expect(reviewsInWindow(rows, 0, NOW)).toHaveLength(rows.length);
  });

  it("states the same period and count on cards and drivers (EN and AR)", () => {
    for (const copy of [en.reviews.intel, ar.reviews.intel]) {
      expect(
        basisLabel(copy, { isAI: true, period: "90d", count: "38" }),
      ).toContain("90d");
      expect(
        basisLabel(copy, { isAI: false, period: "90d", count: "38" }),
      ).toContain("38");
      expect(basisLabel(copy, { isAI: true, period: "90d", count: "38" })).not.toContain("{");
    }
  });
});
