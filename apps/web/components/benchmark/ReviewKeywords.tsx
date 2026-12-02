"use client";

import { useEffect, useId, useState } from "react";
import LogoLoader from "@/components/LogoLoader";
import type {
  ReviewThemeCell,
  ReviewThemeRow,
  ReviewThemeSentiment,
  ReviewThemeSubject,
  ReviewThemesResponse,
} from "@/lib/api-benchmark";
import { useI18n } from "@/lib/i18n/I18nProvider";
import type { Dict } from "@/lib/i18n/en";

const FOCUS =
  "focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-[#3D1D6E]";
const VISIBLE_KEYWORDS = 8;

type ReviewKeywordCopy = Dict["benchmark"]["compare"]["reviewKeywords"];

interface ReviewKeywordsProps {
  data: ReviewThemesResponse | undefined;
  mainKey: string | null;
  loading: boolean;
  fetching: boolean;
  error: unknown;
  onRetry: () => void;
}

interface KeywordEntry {
  row: ReviewThemeRow;
  cell: ReviewThemeCell;
}

const SENTIMENT_LABEL_CLASS: Record<ReviewThemeSentiment, string> = {
  positive: "bg-[#E7F6EC] text-[#116631]",
  neutral: "bg-[#F1F2F5] text-[#5B5565]",
  negative: "bg-[#FDE8EC] text-[#B3123A]",
  mixed: "bg-[#FFF3D6] text-[#8A6100]",
};

const BAR_COLORS = {
  positive: "#8FC9A9",
  neutral: "#C7C2D0",
  negative: "#E2A1B2",
} as const;

function dominantSentiment(cell: ReviewThemeCell): ReviewThemeSentiment {
  const positive = Math.max(0, cell.positive ?? 0);
  const neutral = Math.max(0, cell.neutral ?? 0);
  const negative = Math.max(0, cell.negative ?? 0);
  const total = positive + neutral + negative;
  if (total <= 0) return "neutral";
  if (positive > 0 && negative > 0 && positive / total < 0.6 && negative / total < 0.6) {
    return "mixed";
  }
  if (positive + negative === 0) return "neutral";
  return positive >= negative ? "positive" : "negative";
}

function subjectRole(subject: ReviewThemeSubject, mainKey: string | null, k: ReviewKeywordCopy): string {
  if (subject.key !== mainKey) return subject.kind === "own" ? k.yourLocation : k.googleListing;
  return subject.kind === "own" ? k.yourBranch : k.selectedBusiness;
}

function keywordsForSubject(rows: ReviewThemeRow[], subjectKey: string): KeywordEntry[] {
  return rows
    .map((row) => ({ row, cell: row.cells[subjectKey] }))
    .filter((entry): entry is { row: ReviewThemeRow; cell: ReviewThemeCell } => Boolean(entry.cell && entry.cell.mentions > 0))
    .sort((a, b) => b.cell.mentions - a.cell.mentions || a.row.label.localeCompare(b.row.label));
}

function barShare(cell: ReviewThemeCell): { positive: number; neutral: number; negative: number } {
  const positive = Math.max(0, cell.positive ?? 0);
  const neutral = Math.max(0, cell.neutral ?? 0);
  const negative = Math.max(0, cell.negative ?? 0);
  const total = positive + neutral + negative;
  if (total > 0) {
    return {
      positive: Math.round((positive / total) * 100),
      neutral: Math.round((neutral / total) * 100),
      negative: Math.round((negative / total) * 100),
    };
  }
  return { positive: cell.mentions > 0 ? 100 : 0, neutral: 0, negative: 0 };
}

function SubjectStatus({ subject, onRetry }: { subject: ReviewThemeSubject; onRetry: () => void }) {
  const { t } = useI18n();
  const k = t.benchmark.compare.reviewKeywords;
  const [retryIn, setRetryIn] = useState(Math.max(0, subject.retry_after_seconds));

  useEffect(() => {
    if (subject.retry_after_seconds <= 0) return;
    const timer = window.setInterval(() => {
      setRetryIn((seconds) => Math.max(0, seconds - 1));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [subject.retry_after_seconds]);

  if (subject.status === "pending") {
    return <span role="status" className="text-[11px] font-semibold text-[#6F6685]">{k.analyzing}</span>;
  }
  if (subject.status === "unavailable") {
    return <span className="text-[11px] font-semibold text-[#6F6685]">{k.unavailable}</span>;
  }
  if (subject.status === "error") {
    return (
      <div>
        <p className="text-[11px] font-semibold text-[#B3123A]">{k.subjectError}</p>
        {retryIn > 0 ? (
          <p className="mt-0.5 text-[10px] font-semibold text-[#6F6685]">{k.retryInSeconds(retryIn)}</p>
        ) : null}
        <button
          type="button"
          onClick={onRetry}
          disabled={retryIn > 0}
          aria-label={k.retryBusiness(subject.name ?? subject.key)}
          className={`mt-1 inline-flex min-h-11 items-center rounded-[8px] border border-[#3D1D6E]/25 bg-white px-2 text-[10px] font-bold text-[#3D1D6E] transition active:translate-y-[2px] active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-50 ${FOCUS}`}
        >
          {retryIn > 0 ? k.retryInSeconds(retryIn) : k.retry}
        </button>
      </div>
    );
  }
  return null;
}

/**
 * Keywords are extracted separately for each business from its own reviews in
 * the admin window. The old matrix printed "0 of 0" for a business with no
 * reviews and repeated every peer's keywords across all columns; this view
 * shows only what each location actually talks about, and never lists review
 * text or mention counts.
 */
export default function ReviewKeywords({
  data,
  mainKey,
  loading,
  fetching,
  error,
  onRetry,
}: ReviewKeywordsProps) {
  const { t } = useI18n();
  const k = t.benchmark.compare.reviewKeywords;
  const titleId = useId();
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const subjects = data?.subjects ?? [];
  const pendingCount = subjects.filter((subject) => subject.status === "pending").length;

  return (
    <section
      aria-labelledby={titleId}
      className="mt-4 rounded-[8px] border border-[var(--ui-line)] bg-white p-4 sm:p-5"
    >
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 id={titleId} className="text-[16px] font-bold text-[#14101F]">{k.title}</h2>
          <p className="mt-1 max-w-3xl text-[11px] leading-relaxed text-[#3B2D5E]">{k.description}</p>
        </div>
        {fetching && !loading ? (
          <span role="status" className="rounded-full bg-[#F4F2F7] px-2.5 py-1 text-[10px] font-semibold text-[#6F6685]">
            {k.refreshing}
          </span>
        ) : null}
      </header>

      {error ? (
        <div role="alert" className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-[8px] border border-[#FF4F6E]/35 bg-white px-3 py-2">
          <p className="text-[11px] font-semibold text-[#B3123A]">{k.wholeError}</p>
          <button
            type="button"
            onClick={onRetry}
            className={`inline-flex min-h-11 items-center rounded-[8px] border border-[#3D1D6E]/25 bg-white px-3 text-[10px] font-bold text-[#3D1D6E] transition active:translate-y-[2px] active:scale-[0.98] ${FOCUS}`}
          >
            {k.retry}
          </button>
        </div>
      ) : null}

      {loading ? (
        <div className="mt-3 flex justify-center rounded-[8px] border border-[var(--ui-line)] bg-white px-4 py-10">
          <LogoLoader size={36} label={k.loading} showText />
        </div>
      ) : data ? (
        <>
          {pendingCount > 0 ? (
            <p role="status" className="mt-3 rounded-[8px] border border-[#3D1D6E]/20 bg-[#F3EEFB] px-3 py-2 text-[11px] font-semibold text-[#3D1D6E]">
              {k.pendingBanner(pendingCount)}
            </p>
          ) : null}

          {subjects.length === 0 ? (
            <p className="mt-3 rounded-[8px] border border-dashed border-[var(--ui-line)] bg-white px-4 py-6 text-center text-[12px] text-[#3B2D5E]">
              {k.noReady}
            </p>
          ) : (
            <>
              <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[10px] font-semibold text-[#3B2D5E]">
                <span className="inline-flex items-center gap-1.5">
                  <span aria-hidden className={`h-2 w-2 rounded-full ${BAR_COLORS.positive}`} />
                  {k.positive}
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span aria-hidden className={`h-2 w-2 rounded-full ${BAR_COLORS.neutral}`} />
                  {k.neutral}
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span aria-hidden className={`h-2 w-2 rounded-full ${BAR_COLORS.negative}`} />
                  {k.negative}
                </span>
              </div>
              <div className="mt-3 grid gap-3 lg:grid-cols-2">
                {subjects.map((subject) => {
                  const entries = keywordsForSubject(data.rows, subject.key);
                  const isExpanded = expanded[subject.key] === true;
                  const visible = isExpanded ? entries : entries.slice(0, VISIBLE_KEYWORDS);
                  const ready = subject.status === "ready";
                  const pendingWithKeywords = subject.status === "pending" && entries.length > 0;

                  return (
                    <article
                      key={subject.key}
                      aria-labelledby={`keyword-location-${subject.key}`}
                      className={`rounded-[8px] border bg-white p-4 ${
                        subject.key === mainKey ? "border-[#3D1D6E]/35" : "border-[var(--ui-line)]"
                      }`}
                    >
                      <header className="flex flex-wrap items-start justify-between gap-2 border-b border-[var(--ui-line)] pb-3">
                        <div className="min-w-0">
                          <h3
                            id={`keyword-location-${subject.key}`}
                            dir="auto"
                            className="truncate text-[13px] font-bold text-[#14101F]"
                            title={subject.name ?? undefined}
                          >
                            {subject.name ?? subject.key}
                          </h3>
                          <p className="mt-0.5 text-[9px] font-semibold text-[#6F6685]">
                            {subjectRole(subject, mainKey, k)}
                          </p>
                        </div>
                        {pendingWithKeywords ? (
                          <span role="status" className="rounded-full bg-[#F4F2F7] px-2 py-0.5 text-[9px] font-semibold text-[#6F6685]">
                            {k.analyzing}
                          </span>
                        ) : null}
                      </header>

                      {!ready && !pendingWithKeywords ? (
                        <div className="mt-3">
                          <SubjectStatus
                            key={`${subject.key}:${subject.retry_after_seconds}`}
                            subject={subject}
                            onRetry={onRetry}
                          />
                        </div>
                      ) : entries.length === 0 ? (
                        <p className="mt-3 text-[11px] leading-relaxed text-[#6F6685]">
                          {subject.sample_size === 0 ? k.noReviews : k.noKeywords}
                        </p>
                      ) : (
                        <>
                          <div
                            role="group"
                            aria-label={`${k.chartLabel}: ${subject.name ?? subject.key}`}
                            className="mt-3 space-y-3"
                          >
                            {visible.map(({ row, cell }) => {
                              const share = barShare(cell);
                              const sentiment = dominantSentiment(cell);
                              const aria = `${row.label}: ${share.positive}% ${k.positive}, ${share.neutral}% ${k.neutral}, ${share.negative}% ${k.negative}`;
                              return (
                                <div key={row.key}>
                                  <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                                    <p dir="auto" className="break-words text-[12px] font-semibold leading-snug text-[#14101F]">
                                      {row.label}
                                    </p>
                                    <span className={`rounded-full px-2 py-0.5 text-[9px] font-bold ${SENTIMENT_LABEL_CLASS[sentiment]}`}>
                                      {k[sentiment]}
                                    </span>
                                  </div>
                                  <div
                                    role="img"
                                    aria-label={aria}
                                    style={{
                                      display: "flex",
                                      height: 6,
                                      gap: 1,
                                      marginTop: 7,
                                      overflow: "hidden",
                                      borderRadius: 999,
                                      background: "#F7F6FA",
                                    }}
                                  >
                                    {share.positive > 0 ? (
                                      <span
                                        data-segment="positive"
                                        style={{
                                          width: `${share.positive}%`,
                                          background: BAR_COLORS.positive,
                                        }}
                                      />
                                    ) : null}
                                    {share.neutral > 0 ? (
                                      <span
                                        data-segment="neutral"
                                        style={{
                                          width: `${share.neutral}%`,
                                          background: BAR_COLORS.neutral,
                                        }}
                                      />
                                    ) : null}
                                    {share.negative > 0 ? (
                                      <span
                                        data-segment="negative"
                                        style={{
                                          width: `${share.negative}%`,
                                          background: BAR_COLORS.negative,
                                        }}
                                      />
                                    ) : null}
                                  </div>
                                </div>
                              );
                            })}
                          </div>

                          {entries.length > VISIBLE_KEYWORDS ? (
                            <button
                              type="button"
                              aria-expanded={isExpanded}
                              onClick={() =>
                                setExpanded((current) => ({ ...current, [subject.key]: !isExpanded }))
                              }
                              className={`mt-3 inline-flex min-h-9 items-center text-[10px] font-bold text-[#3D1D6E] underline underline-offset-2 ${FOCUS}`}
                            >
                              {isExpanded ? k.showFewerKeywords : k.showAllKeywords}
                            </button>
                          ) : null}
                        </>
                      )}
                    </article>
                  );
                })}
              </div>
            </>
          )}
        </>
      ) : !error ? (
        <p className="mt-3 rounded-[8px] border border-dashed border-[var(--ui-line)] bg-white px-4 py-6 text-center text-[12px] text-[#3B2D5E]">{k.noReady}</p>
      ) : null}
    </section>
  );
}
