"use client";

import type { ReactNode } from "react";
import {
  CARD_SLICE_KEYS,
  dominantSentiment,
  sliceCopy,
  type ReviewSliceCounts,
  type ReviewSliceKey,
} from "./review-slices";

export type { ReviewSliceCounts, ReviewSliceKey } from "./review-slices";

type Tone = "positive" | "negative" | "warn" | "neutral";

const TONE_VALUE: Record<Tone, string> = {
  positive: "text-emerald-700 dark:text-emerald-300",
  negative: "text-red-600 dark:text-red-300",
  warn: "text-amber-700 dark:text-amber-300",
  neutral: "text-[var(--ui-text)]",
};

const TONE_DOT: Record<Tone, string> = {
  positive: "bg-emerald-500",
  negative: "bg-red-500",
  warn: "bg-amber-500",
  neutral: "bg-deep-violet",
};

function toneOf(key: ReviewSliceKey): Tone {
  if (key === "positive") return "positive";
  if (key === "negative" || key === "abusive") return "negative";
  if (key === "unanswered" || key === "flagged") return "warn";
  return "neutral";
}

/**
 * Facts and figures for the reviews inbox: 10 uniform cards in two clean rows.
 * Every button is a working filter whose number comes from the shared slice
 * predicate, so the count shown always equals the reviews in the slice it opens.
 */
export default function ReviewSummaryCards({
  counts,
  avgRating,
  active,
  onSelect,
  locale,
  headerRight,
}: {
  counts: ReviewSliceCounts;
  avgRating: number | null;
  active: ReviewSliceKey;
  onSelect: (key: ReviewSliceKey) => void;
  locale: string;
  headerRight?: ReactNode;
}) {
  const copy = sliceCopy(locale);
  const fmt = (n: number) =>
    new Intl.NumberFormat(locale === "ar" ? "ar-SA-u-nu-latn" : "en-US").format(n);
  const dominant = dominantSentiment(counts);

  const tileClass = (isActive: boolean) =>
    `flex min-h-[108px] min-w-0 flex-col justify-center rounded-[12px] border px-3.5 py-3 text-start transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-deep-violet/40 ${
      isActive
        ? "border-deep-violet bg-deep-violet/[0.06] shadow-[0_6px_16px_-12px_rgba(61,29,110,0.45)]"
        : "border-[var(--ui-line)] bg-[var(--ui-surface)] hover:border-deep-violet/30"
    }`;

  const label = (text: string, tone: Tone) => (
    <span className="flex items-center gap-1.5 text-[9.5px] font-bold uppercase tracking-[0.03em] text-[var(--ui-ink-2)]">
      <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${TONE_DOT[tone]}`} aria-hidden />
      <span className="truncate">{text}</span>
    </span>
  );

  const sentimentTone: Tone = dominant ? toneOf(dominant) : "neutral";
  const segments: { key: ReviewSliceKey; label: string; count: number; tone: Tone }[] = [
    { key: "positive", label: copy.labels.positive, count: counts.positive, tone: "positive" },
    { key: "neutral", label: copy.labels.neutral, count: counts.neutral, tone: "warn" },
    { key: "negative", label: copy.labels.negative, count: counts.negative, tone: "negative" },
  ];

  return (
    <div className="space-y-3">
      {headerRight && (
        <div className="flex flex-wrap items-center justify-end gap-2">{headerRight}</div>
      )}
      <div className="grid grid-cols-2 gap-2.5 md:grid-cols-5">
        <button type="button" onClick={() => onSelect("all")} aria-pressed={active === "all"} className={tileClass(active === "all")}>
          {label(copy.labels.all, "neutral")}
          <span className={`mt-1.5 block text-[22px] font-bold leading-tight tabular-nums ${TONE_VALUE.neutral}`}>
            {fmt(counts.all)}
          </span>
        </button>

        {/* Overall sentiment is derived from the sentiment buckets: its value
            names the dominant bucket and clicking opens that exact slice. */}
        <button
          type="button"
          onClick={() => dominant && onSelect(dominant)}
          aria-pressed={!!dominant && active === dominant}
          className={tileClass(!!dominant && active === dominant)}
        >
          {label(copy.sentiment, sentimentTone)}
          <span className={`mt-1.5 block truncate text-[17px] font-bold leading-tight ${TONE_VALUE[sentimentTone]}`}>
            {dominant ? copy.labels[dominant] : copy.noReviews}
          </span>
          <span className="mt-0.5 block truncate text-[10.5px] text-[var(--ui-ink-2)]">
            {avgRating === null
              ? copy.noReviews
              : `${avgRating.toFixed(1)} ★ ${copy.avg} · ${fmt(counts[dominant!])} ${copy.mostlyLabel} ${fmt(counts.all)}`}
          </span>
        </button>

        {CARD_SLICE_KEYS.map((key) => {
          const tone = toneOf(key);
          return (
            <button
              key={key}
              type="button"
              onClick={() => onSelect(key)}
              aria-pressed={active === key}
              className={tileClass(active === key)}
            >
              {label(copy.labels[key], tone)}
              <span className={`mt-1.5 block text-[22px] font-bold leading-tight tabular-nums ${TONE_VALUE[tone]}`}>
                {fmt(counts[key])}
              </span>
            </button>
          );
        })}
      </div>

      {counts.all > 0 && (
        <div className="rounded-[12px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-4">
          <div className="flex items-center justify-between gap-2">
            <span className="text-[10px] font-bold uppercase tracking-[0.06em] text-[var(--ui-ink-2)]">
              {copy.sentimentMix}
            </span>
            <span className="text-[11px] font-semibold tabular-nums text-[var(--ui-ink-2)]">
              {fmt(counts.all)}
            </span>
          </div>
          <div className="mt-3 flex h-2.5 w-full overflow-hidden rounded-full bg-ink/[0.06] dark:bg-fog/[0.08]">
            {segments.map((s) =>
              s.count > 0 ? (
                <button
                  key={s.key}
                  type="button"
                  onClick={() => onSelect(s.key)}
                  title={`${s.label}: ${fmt(s.count)}`}
                  aria-label={`${s.label}: ${fmt(s.count)}`}
                  style={{ width: `${(s.count / counts.all) * 100}%` }}
                  className={`h-full transition hover:opacity-80 ${TONE_DOT[s.tone]}`}
                />
              ) : null,
            )}
          </div>
          <div className="mt-2.5 flex flex-wrap gap-x-5 gap-y-1">
            {segments.map((s) => (
              <button
                key={s.key}
                type="button"
                onClick={() => onSelect(s.key)}
                className="inline-flex items-center gap-1.5 text-[11.5px] font-semibold text-[var(--ui-text)] hover:text-deep-violet"
              >
                <span className={`h-2 w-2 rounded-full ${TONE_DOT[s.tone]}`} />
                {s.label}: {fmt(s.count)}
                <span className="font-normal text-[var(--ui-ink-2)]">
                  ({Math.round((s.count / counts.all) * 100)}%)
                </span>
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
