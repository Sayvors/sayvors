/** Shared review window for the intelligence view.
 *
 * The stored AI report is requested with `days=<intelDays>`; the local
 * drivers table and heuristic cards previously used every review in memory,
 * so their counts disagreed with the cards above them. Both now use this same
 * window.
 */

export interface DatedReview {
  createdAt: string;
}

/** Inclusive UTC cutoff for a `days` window; `days <= 0` means all time. */
export function periodCutoff(days: number, now: Date = new Date()): number | null {
  if (!Number.isFinite(days) || days <= 0) return null;
  return now.getTime() - days * 24 * 60 * 60 * 1000;
}

/** Basis line shown on both the insight cards and the drivers table. */
export function basisLabel(
  copy: { basisLocal: string; basisAi: string },
  { isAI, period, count }: { isAI: boolean; period: string; count: string },
): string {
  const template = isAI ? copy.basisAi : copy.basisLocal;
  return template.replaceAll("{period}", period).replaceAll("{count}", count);
}

export function reviewsInWindow<T extends DatedReview>(
  reviews: T[],
  days: number,
  now: Date = new Date(),
): T[] {
  const cutoff = periodCutoff(days, now);
  if (cutoff === null) return reviews;
  return reviews.filter((r) => {
    const ts = Date.parse(r.createdAt);
    // Keep rows with an unparseable timestamp rather than silently dropping
    // them; the backend applies its own date filter to the stored report.
    return !Number.isFinite(ts) || ts >= cutoff;
  });
}
