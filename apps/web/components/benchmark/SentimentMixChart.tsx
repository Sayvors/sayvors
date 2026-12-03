"use client";


import LocationTopics from "@/components/benchmark/LocationTopics";
import { ChartEmpty, ChartLegend } from "@/components/charts/ChartPrimitives";
import { useI18n } from "@/lib/i18n/I18nProvider";
import type { ComparisonSubject, ReviewTopicsResponse } from "@/lib/api-benchmark";

const COLORS = {
  positive: "#8FC9A9",
  neutral: "#C7C2D0",
  negative: "#E2A1B2",
} as const;

const FOCUS =
  "focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-[#3D1D6E]";

function sentimentShares(subject: ComparisonSubject) {
  const positive = subject.facts.positive_pct;
  const negative = subject.facts.negative_pct;
  if (positive == null && negative == null) return null;
  const pos = Math.max(0, Math.min(100, positive ?? 0));
  const neg = Math.max(0, Math.min(100, negative ?? 0));
  const neutral = Math.max(0, 100 - pos - neg);
  return { positive: pos, neutral, negative: neg };
}

function VerticalBars({
  name,
  shares,
  labels,
}: {
  name: string;
  shares: { positive: number; neutral: number; negative: number };
  labels: { positive: string; neutral: string; negative: string };
}) {
  const bars = [
    { key: "positive" as const, value: shares.positive, color: COLORS.positive, label: labels.positive },
    { key: "neutral" as const, value: shares.neutral, color: COLORS.neutral, label: labels.neutral },
    { key: "negative" as const, value: shares.negative, color: COLORS.negative, label: labels.negative },
  ];
  return (
    <div
      role="img"
      aria-label={`${name}: ${Math.round(shares.positive)}% ${labels.positive}, ${Math.round(shares.neutral)}% ${labels.neutral}, ${Math.round(shares.negative)}% ${labels.negative}`}
      className="mt-3 flex items-end justify-center gap-3"
      style={{ height: 132 }}
    >
      {bars.map((bar) => {
        const pct = Math.round(bar.value);
        const barHeight = Math.max(pct > 0 ? 4 : 2, (pct / 100) * 96);
        return (
          <div key={bar.key} className="flex w-12 flex-col items-center justify-end gap-1">
            <span className="text-[10px] font-bold text-[#14101F]">{pct}%</span>
            <div className="flex h-24 w-full items-end rounded-t-[4px] bg-[#F1F2F5]">
              <span
                data-segment={bar.key}
                className="w-full rounded-t-[4px]"
                style={{ height: `${barHeight}px`, background: bar.color }}
              />
            </div>
            <span className="text-[9px] font-semibold text-[#6F6685]">{bar.label}</span>
          </div>
        );
      })}
    </div>
  );
}

/**
 * Cumulative sentiment per location as vertical bar charts, with Google review
 * topics shown below for the same admin window.
 */
export default function SentimentMixChart({
  subjects,
  mainKey,
  windowLabel,
  topicsData,
  topicsLoading,
  topicsFetching,
  topicsError,
  onRetryTopics,
}: {
  subjects: ComparisonSubject[];
  mainKey: string | null;
  windowLabel: string;
  topicsData?: ReviewTopicsResponse;
  topicsLoading?: boolean;
  topicsFetching?: boolean;
  topicsError?: unknown;
  onRetryTopics?: () => void;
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
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div className="max-w-3xl">
          <p className="text-[10px] font-bold uppercase tracking-[0.14em] text-[#B0338A]">
            {windowLabel}
          </p>
          <h2 id="sentiment-mix-title" className="mt-1 text-[18px] font-bold text-[#14101F]">
            {c.sentimentMixTitle}
          </h2>
          <p className="mt-1 text-[11px] leading-relaxed text-[#3B2D5E]">
            {c.sentimentMixDesc(windowLabel)}
          </p>
        </div>
      </header>

      <ChartLegend
        items={[
          { label: b.sentimentPositive, color: COLORS.positive },
          { label: b.sentimentNeutral, color: COLORS.neutral },
          { label: b.sentimentNegative, color: COLORS.negative },
        ]}
        className="mt-3"
      />

      {available.length === 0 ? (
        <ChartEmpty label={c.noDataAvailable} className="mt-4 h-24" />
      ) : (
        <div className="mt-4 grid gap-3 [grid-template-columns:repeat(auto-fit,minmax(260px,1fr))]">
          {available.map((subject) => {
            const shares = sentimentShares(subject);
            const name = subject.name || subject.key;
            const role =
              subject.key === mainKey ? c.yourBusiness : subject.kind === "own" ? c.yourLocation : c.googleListing;
            return (
              <article
                key={subject.key}
                className={`flex flex-col rounded-[12px] border bg-white p-4 shadow-[0_1px_2px_rgba(20,16,31,0.04)] ${
                  subject.key === mainKey ? "border-[#3D1D6E]/30" : "border-[var(--ui-line)]"
                }`}
              >
                <header className="flex items-start justify-between gap-3 border-b border-[var(--ui-line)] pb-3">
                  <div className="min-w-0 flex-1">
                    <p
                      dir="auto"
                      className="truncate text-[14px] font-bold leading-snug text-[#14101F]"
                      title={name}
                    >
                      {name}
                    </p>
                    <div className="mt-1.5 flex flex-wrap items-center gap-2">
                      <span
                        className={`inline-flex items-center rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                          subject.key === mainKey
                            ? "bg-[#3D1D6E]/8 text-[#3D1D6E]"
                            : "bg-[#F4F2F7] text-[#5D556F]"
                        }`}
                      >
                        {role}
                      </span>
                    </div>
                  </div>
                  {subject.maps_url ? (
                    <a
                      href={subject.maps_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      aria-label={`${b.openInGoogleMaps}: ${name}`}
                      title={b.openInGoogleMaps}
                      className={`inline-flex shrink-0 items-center gap-1.5 rounded-[8px] border border-[#3D1D6E]/15 bg-[#FBFAFF] px-2.5 py-1.5 text-[11px] font-semibold text-[#3D1D6E] transition hover:border-[#3D1D6E]/30 hover:bg-[#F4F2F7] ${FOCUS}`}
                    >
                      <svg viewBox="0 0 16 16" fill="none" className="h-3.5 w-3.5" aria-hidden>
                        <path
                          d="M8 1.75a4.25 4.25 0 0 0-4.25 4.25c0 3 4.25 8.25 4.25 8.25s4.25-5.25 4.25-8.25A4.25 4.25 0 0 0 8 1.75Z"
                          stroke="currentColor"
                          strokeWidth="1.5"
                        />
                        <circle cx="8" cy="6" r="1.5" stroke="currentColor" strokeWidth="1.5" />
                      </svg>
                      <span>{b.openInGoogleMaps}</span>
                    </a>
                  ) : null}
                </header>
                {shares ? (
                  <VerticalBars
                    name={name}
                    shares={shares}
                    labels={{
                      positive: b.sentimentPositive,
                      neutral: b.sentimentNeutral,
                      negative: b.sentimentNegative,
                    }}
                  />
                ) : (
                  <ChartEmpty label={c.sentimentMixNoData} className="mt-4 h-24" />
                )}
              </article>
            );
          })}
        </div>
      )}

      <div className="mt-5 border-t border-[var(--ui-line)] pt-4">
        <div className="mb-2">
          <p className="text-[14px] font-bold text-[#14101F]">{c.googleTopicsTitle}</p>
          <p className="mt-0.5 text-[11px] leading-relaxed text-[#3B2D5E]">{c.googleTopicsDesc}</p>
        </div>
        <LocationTopics
          key={`topics-${subjects.map((s) => s.key).join("|")}`}
          data={topicsData}
          mainKey={mainKey}
          loading={topicsLoading ?? false}
          fetching={topicsFetching ?? false}
          error={topicsError}
          onRetry={onRetryTopics ?? (() => {})}
          cumulative={Object.fromEntries(
            subjects.map((s) => [s.key, sentimentShares(s)]),
          )}
          embedded
        />
      </div>
    </section>
  );
}
