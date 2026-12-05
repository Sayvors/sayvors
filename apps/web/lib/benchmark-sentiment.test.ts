import { describe, expect, it } from "vitest";

import type { ComparisonSubject } from "./api-benchmark";
import { sentimentShares } from "./benchmark-sentiment";

function subject(positive: number | null, negative: number | null) {
  return { facts: { positive_pct: positive, negative_pct: negative } } as unknown as ComparisonSubject;
}

describe("sentimentShares", () => {
  it("returns null when no sentiment is known", () => {
    expect(sentimentShares(subject(null, null))).toBeNull();
  });

  it("derives neutral as the remainder", () => {
    expect(sentimentShares(subject(60, 25))).toEqual({
      positive: 60,
      neutral: 15,
      negative: 25,
    });
  });

  it("treats a missing side as zero and clamps out-of-range values", () => {
    expect(sentimentShares(subject(120, null))).toEqual({
      positive: 100,
      neutral: 0,
      negative: 0,
    });
  });
});
