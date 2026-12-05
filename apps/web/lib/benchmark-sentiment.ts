import type { ComparisonSubject } from "./api-benchmark";

export type SentimentShares = {
  positive: number;
  neutral: number;
  negative: number;
};

/** Positive/neutral/negative split for one comparison subject.
 *
 * The API sends positive and negative percentages; neutral is the remainder.
 * Returns null when neither is known (no reviews in the window), so callers
 * can render an empty state instead of a misleading 100% bar.
 */
export function sentimentShares(subject: ComparisonSubject): SentimentShares | null {
  const positive = subject.facts.positive_pct;
  const negative = subject.facts.negative_pct;
  if (positive == null && negative == null) return null;
  const pos = Math.max(0, Math.min(100, positive ?? 0));
  const neg = Math.max(0, Math.min(100, negative ?? 0));
  const neutral = Math.max(0, 100 - pos - neg);
  return { positive: pos, neutral, negative: neg };
}
