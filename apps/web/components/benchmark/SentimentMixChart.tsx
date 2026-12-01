"use client";

import { useI18n } from "@/lib/i18n/I18nProvider";
import type { ComparisonSubject } from "@/lib/api-benchmark";

const COLORS = {
  positive: "#8FC9A9",
  neutral: "#C7C2D0",
  negative: "#E2A1B2",
} as const;

function sentimentShares(subject: ComparisonSubject) {
  const positive = subject.facts.positive_pct;
  const negative = subject.facts.negative_pct;
  if (positive == null && negative == null) return null;
  const pos = Math.max(0, Math.min(100, positive ?? 0));
  const neg = Math.max(0, Math.min(100, negative ?? 0));
  const neutral = Math.max(0, 100 - pos - neg);
  return { positive: pos, neutral, negative: neg };
}

/**
 * One horizontal stacked bar per business, using the same admin window as the
 * period table. The chart deliberately compares only sentiment: review volume,
 * response coverage and lifetime ratings stay in their own sections.
 */
export default function SentimentMixChart({
  subjects,
  mainKey,
  windowLabel,
}: {
  subjects: ComparisonSubject[];
  mainKey: string | null;
  windowLabel: string;
}) {
  const { t } = useI18n();
  const b = t.benchmark;
  const c = t.benchmark.compare;
  const available = subjects.filter((subject) => subject.available);

  return (
    <section
      aria-labelledby="sentiment-mix-title"
      className="mt-4 rounded-[8px] border border-[var(--ui-line)] bg-white p-4 sm:p-5"
    >
      <header className="max-w-3xl">
        <p className="text-[10px] font-bold uppercase tracking-[0.14em] text-[#B0338A]">
          {windowLabel}
        </p>
        <h2 id="sentiment-mix-title" className="mt-1 text-[18px] font-bold text-[#14101F]">
          {c.sentimentMixTitle}
        </h2>
        <p className="mt-1 text-[11px] leading-relaxed text-[#3B2D5E]">
          {c.sentimentMixDesc(windowLabel)}
        </p>
      </header>

      <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-[10px] font-semibold text-[#3B2D5E]">
        <span className="inline-flex items-center gap-1.5">
          <span aria-hidden className="h-2 w-2 rounded-full" style={{ background: COLORS.positive }} />
          {b.sentimentPositive}
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span aria-hidden className="h-2 w-2 rounded-full" style={{ background: COLORS.neutral }} />
          {b.sentimentNeutral}
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span aria-hidden className="h-2 w-2 rounded-full" style={{ background: COLORS.negative }} />
          {b.sentimentNegative}
        </span>
      </div>

      {available.length === 0 ? (
        <p className="mt-4 text-[11px] text-[#6F6685]">{c.noDataAvailable}</p>
      ) : (
        <div className="mt-3 space-y-3">
          {available.map((subject) => {
            const shares = sentimentShares(subject);
            const name = subject.name || subject.key;
            return (
              <div key={subject.key}>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p dir="auto" className="min-w-0 break-words text-[12px] font-semibold text-[#14101F]">
                    {name}
                  </p>
                  <span className="text-[9px] font-semibold text-[#6F6685]">
                    {subject.key === mainKey ? c.yourBusiness : subject.kind === "own" ? c.yourLocation : c.googleListing}
                  </span>
                </div>
                {shares ? (
                  <div
                    role="img"
                    aria-label={`${name}: ${Math.round(shares.positive)}% ${b.sentimentPositive}, ${Math.round(shares.neutral)}% ${b.sentimentNeutral}, ${Math.round(shares.negative)}% ${b.sentimentNegative}`}
                    style={{
                      display: "flex",
                      height: 10,
                      gap: 1,
                      marginTop: 7,
                      overflow: "hidden",
                      borderRadius: 999,
                      background: "#F1F2F5",
                    }}
                  >
                    {shares.positive > 0 ? (
                      <span
                        data-segment="positive"
                        style={{ width: `${shares.positive}%`, background: COLORS.positive }}
                      />
                    ) : null}
                    {shares.neutral > 0 ? (
                      <span
                        data-segment="neutral"
                        style={{ width: `${shares.neutral}%`, background: COLORS.neutral }}
                      />
                    ) : null}
                    {shares.negative > 0 ? (
                      <span
                        data-segment="negative"
                        style={{ width: `${shares.negative}%`, background: COLORS.negative }}
                      />
                    ) : null}
                  </div>
                ) : (
                  <p className="mt-1.5 text-[10px] text-[#6F6685]">{c.sentimentMixNoData}</p>
                )}
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}
