"use client";

import { useI18n } from "@/lib/i18n/I18nProvider";
import type { ComparisonSubject, SubjectReviews } from "@/lib/api-benchmark";
import { formatPercent } from "@/lib/benchmark-format";


type RowKey = "reviews" | "response" | "unanswered" | "positive";

/**
 * One table for the admin-selected window. It deliberately has no average
 * rating row and no rating-change row: the only rating below the lifetime hero
 * is movement, because a competitor's window average and our lifetime rating
 * are not comparable, and the 90-day rating change is not reliably available.
 */
export default function PeriodTable({
  subjects,
  reviews,
  mainKey,
  windowLabel,
  reviewsLoading,
}: {
  subjects: ComparisonSubject[];
  reviews: SubjectReviews[];
  mainKey: string | null;
  windowLabel: string;
  reviewsLoading: boolean;
}) {
  const { t } = useI18n();
  const c = t.benchmark.compare;
  const reviewsByKey = new Map(reviews.map((subject) => [subject.key, subject]));

  function windowValue(subject: ComparisonSubject): { value: string; note: string | null } {
    const metrics = subject.metrics;
    if (metrics.period_reviews == null) return { value: "—", note: null };
    if (metrics.period_reviews_basis === "sampled") {
      return metrics.sample_capped
        ? { value: c.sampleCapped, note: c.sampleBasis }
        : { value: String(metrics.period_reviews), note: c.availableBasis };
    }
    const note =
      metrics.period_reviews_basis === "provider_delta"
        ? c.providerDeltaBasis
        : metrics.period_reviews_basis === "stored_rows"
          ? c.storedRowsBasis
          : metrics.sample_capped
            ? c.sampleBasis
            : null;
    return { value: String(metrics.period_reviews), note };
  }

  const rows: Array<{
    key: RowKey;
    label: string;
    cell: (subject: ComparisonSubject) => { value: string; note: string | null; tone?: "good" | "bad" };
  }> = [
    {
      key: "reviews",
      label: c.reviewsAdded,
      cell: windowValue,
    },
    {
      key: "response",
      label: c.responseRate,
      cell: (subject) => {
        const summary = reviewsByKey.get(subject.key)?.summary;
        if (!summary) {
          return {
            value: reviewsLoading ? "…" : "—",
            note: reviewsLoading ? t.common.loading : null,
          };
        }
        if (summary.response_rate == null) {
          return { value: "—", note: c.noResponseSample };
        }
        return {
          value: `${summary.response_rate}%`,
          note: summary.sample_capped ? c.sampleCapped : null,
        };
      },
    },
    {
      key: "unanswered",
      label: c.unansweredReviews,
      cell: (subject) => {
        const summary = reviewsByKey.get(subject.key)?.summary;
        if (!summary) {
          return {
            value: reviewsLoading ? "…" : "—",
            note: reviewsLoading ? t.common.loading : null,
          };
        }
        if (summary.window_total <= 0) {
          return { value: "—", note: c.noResponseSample };
        }
        return {
          value: String(summary.unanswered),
          note: summary.sample_capped ? c.sampleCapped : null,
          tone: summary.unanswered > 0 ? "bad" : "good",
        };
      },
    },
    {
      key: "positive",
      label: c.positiveSentiment,
      cell: (subject) => {
        const metrics = subject.metrics;
        const pct = subject.facts.positive_pct;
        return {
          value: pct == null ? "—" : formatPercent(pct),
          note:
            metrics.sample_capped
              ? c.sampleCapped
              : metrics.sample_size
                ? c.sampleEvidenceNote(metrics.sample_size)
                : null,
        };
      },
    },
  ];

  return (
    <section
      aria-labelledby="period-title"
      className="mt-4 rounded-[8px] border border-[var(--ui-line)] bg-white p-4 sm:p-5"
    >
      <header className="max-w-3xl">
        <span
          tabIndex={0}
          role="note"
          title={c.windowManagedByAdmin}
          className="inline-flex items-center gap-1.5 rounded-full bg-[#3D1D6E] px-3 py-1 text-[12px] font-bold text-white shadow-[0_1px_2px_rgba(61,29,110,0.25)] outline-none transition focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-[#3D1D6E] focus-visible:outline-offset-2"
        >
          <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-[#FF4F6E]" />
          {windowLabel}
        </span>
        <h2 id="period-title" className="mt-2 text-[18px] font-bold text-[#14101F]">
          {(() => {
            const title = c.periodTitle(windowLabel);
            const lower = windowLabel.toLowerCase();
            const parts = title.split(lower);
            if (parts.length < 2) return title;
            return (
              <>
                {parts[0]}
                <span className="text-[#3D1D6E]">{lower}</span>
                {parts.slice(1).join(lower)}
              </>
            );
          })()}
        </h2>
        <p className="mt-1 text-[11px] leading-relaxed text-[#3B2D5E]">{c.periodDesc}</p>
      </header>

      {/* A matrix cannot fit a phone; say so instead of letting the clipped
          column look like a bug. Hidden when the table fits. */}
      <p className="mt-3 text-[10px] font-semibold text-[#6F6685] sm:hidden">
        {c.swipeToCompare}
      </p>
      <div className="mt-2 overflow-x-auto sm:mt-4">
        <table className="w-full border-collapse text-left" style={{ minWidth: 620 }}>
          <caption className="sr-only">{c.periodTitle(windowLabel)}</caption>
          <thead>
            <tr>
              <th
                scope="col"
                className="sticky left-0 z-10 w-[112px] border-b border-r border-[var(--ui-line)] bg-[#FAFAFB] px-2 py-2 text-[10px] font-bold uppercase tracking-wide text-[#3B2D5E] sm:w-[160px] sm:px-3"
              >
                {c.business}
              </th>
              {subjects.map((subject) => (
                <th
                  key={subject.key}
                  scope="col"
                  className={`min-w-[132px] border-b border-r border-[var(--ui-line)] px-3 py-2 align-bottom last:border-r-0 sm:min-w-[140px] ${
                    subject.key === mainKey ? "bg-[#F3EEFB]" : "bg-[#FAFAFB]"
                  }`}
                >
                  <span className="line-clamp-2 block break-words text-[11px] font-bold text-[#14101F]" title={subject.name ?? undefined}>
                    {subject.name || "—"}
                  </span>
                  <span className="mt-0.5 block text-[9px] font-semibold text-[#6F6685]">
                    {subject.kind === "own" ? c.yourLocation : c.googleListing}
                  </span>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.key}>
                <th
                  scope="row"
                  className="sticky left-0 z-10 border-b border-r border-[var(--ui-line)] bg-white px-2 py-2.5 text-[10.5px] font-semibold text-[#14101F] sm:px-3 sm:py-3 sm:text-[11px]"
                >
                  {row.label}
                </th>
                {subjects.map((subject) => {
                  const cell = row.cell(subject);
                  const toneClass =
                    cell.tone === "good"
                      ? "text-[#116631]"
                      : cell.tone === "bad"
                        ? "text-[#B3123A]"
                        : "text-[#14101F]";
                  return (
                    <td
                      key={subject.key}
                      className={`border-b border-r border-[var(--ui-line)] px-3 py-3 last:border-r-0 ${
                        subject.key === mainKey ? "bg-[#FBF9FE]" : ""
                      }`}
                    >
                      <span className={`block font-display text-[16px] font-bold leading-tight tabular-nums sm:text-[18px] ${toneClass}`}>
                        {cell.value}
                      </span>
                      {cell.note ? (
                        <span className="mt-1 block text-[9px] leading-snug text-[#6F6685]">{cell.note}</span>
                      ) : null}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <p className="mt-3 text-[10px] leading-relaxed text-[#6F6685]">{c.periodEvidenceNote}</p>
      {subjects.some((subject) => !subject.available) ? (
        <ul className="mt-2 space-y-1">
          {subjects.filter((subject) => !subject.available).map((subject) => (
            <li key={subject.key} className="text-[10px] text-[#B3123A]">
              <span className="font-semibold">{subject.name || subject.key}:</span> {subject.reason}
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  );
}
