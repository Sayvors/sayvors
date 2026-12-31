"use client";

import type { ReactNode } from "react";

export type ReviewSummaryKey =
  | "all"
  | "unanswered"
  | "flagged"
  | "replied"
  | "positive"
  | "negative"
  | "abusive"
  | "removed";

export interface ReviewSummaryCounts {
  all: number;
  unanswered: number;
  flagged: number;
  replied: number;
  positive: number;
  negative: number;
  abusive: number;
  removed: number;
}

interface Copy {
  title: string;
  total: string;
  sentiment: string;
  positiveSentiment: string;
  mostlyPositive: string;
  mixed: string;
  mostlyNegative: string;
  negativeSentiment: string;
  noReviews: string;
  avgRating: string;
  unanswered: string;
  flagged: string;
  replied: string;
  positiveLabel: string;
  negativeLabel: string;
  abusive: string;
  removed: string;
}

const EN: Copy = {
  title: "Reviews",
  total: "Total reviews",
  sentiment: "Overall sentiment",
  positiveSentiment: "Positive",
  mostlyPositive: "Mostly positive",
  mixed: "Mixed",
  mostlyNegative: "Mostly negative",
  negativeSentiment: "Negative",
  noReviews: "No reviews yet",
  avgRating: "avg",
  unanswered: "Unanswered",
  flagged: "Flagged",
  replied: "Replied",
  positiveLabel: "Positive",
  negativeLabel: "Negative",
  abusive: "Abusive",
  removed: "Removed",
};

const AR: Copy = {
  title: "التقييمات",
  total: "إجمالي التقييمات",
  sentiment: "المشاعر العامة",
  positiveSentiment: "إيجابية",
  mostlyPositive: "إيجابية في الغالب",
  mixed: "مختلطة",
  mostlyNegative: "سلبية في الغالب",
  negativeSentiment: "سلبية",
  noReviews: "لا تقييمات بعد",
  avgRating: "متوسط",
  unanswered: "بلا رد",
  flagged: "مُبلّغ عنها",
  replied: "تم الرد",
  positiveLabel: "إيجابية",
  negativeLabel: "سلبية",
  abusive: "مسيئة",
  removed: "محذوفة",
};

function sentimentOf(counts: ReviewSummaryCounts, copy: Copy): string {
  if (counts.all === 0) return copy.noReviews;
  const pos = counts.positive;
  const neg = counts.negative;
  if (neg === 0) return copy.positiveSentiment;
  if (pos === 0) return copy.negativeSentiment;
  const ratio = pos / (pos + neg);
  if (ratio >= 0.8) return copy.mostlyPositive;
  if (ratio >= 0.35) return copy.mixed;
  return copy.mostlyNegative;
}

function Tile({
  label,
  value,
  detail,
  active,
  tone,
  onClick,
}: {
  label: string;
  value: string | number;
  detail?: string;
  active?: boolean;
  tone?: "positive" | "negative" | "warn";
  onClick: () => void;
}) {
  const toneCls =
    tone === "positive"
      ? "text-emerald-700 dark:text-emerald-300"
      : tone === "negative"
        ? "text-red-600 dark:text-red-300"
        : tone === "warn"
          ? "text-amber-700 dark:text-amber-300"
          : "text-[var(--ui-text)]";
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={active}
      className={`min-w-[110px] flex-1 rounded-[12px] border px-3 py-2.5 text-start transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-deep-violet/40 ${
        active
          ? "border-deep-violet bg-deep-violet/[0.06] shadow-[0_6px_16px_-12px_rgba(61,29,110,0.45)]"
          : "border-[var(--ui-line)] bg-[var(--ui-surface)] hover:border-deep-violet/30"
      }`}
    >
      <span className="block text-[10px] font-bold uppercase tracking-[0.06em] text-[var(--ui-ink-2)]">
        {label}
      </span>
      <span className={`mt-1 block text-[19px] font-bold tabular-nums leading-tight ${toneCls}`}>
        {value}
      </span>
      {detail && (
        <span className="mt-0.5 block text-[10.5px] text-[var(--ui-ink-2)]">{detail}</span>
      )}
    </button>
  );
}

/**
 * Facts and figures for the reviews inbox. Every tile is a working filter:
 * clicking it opens the matching review slice with a breadcrumb back to all.
 */
export default function ReviewSummaryCards({
  counts,
  avgRating,
  active,
  onSelect,
  locale,
  headerRight,
}: {
  counts: ReviewSummaryCounts;
  avgRating: number | null;
  active: ReviewSummaryKey;
  onSelect: (key: ReviewSummaryKey) => void;
  locale: string;
  headerRight?: ReactNode;
}) {
  const copy = locale === "ar" ? AR : EN;
  const fmt = (n: number) =>
    new Intl.NumberFormat(locale === "ar" ? "ar-SA-u-nu-latn" : "en-US").format(n);
  const avg =
    avgRating === null ? "" : `${avgRating.toFixed(1)} ★ ${copy.avgRating}`;

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-[18px] font-bold tracking-tight text-ink dark:text-fog sm:text-[22px]">
          {copy.title}
        </h1>
        {headerRight}
      </div>
      <div className="flex flex-wrap gap-2">
        <Tile label={copy.total} value={fmt(counts.all)} active={active === "all"} onClick={() => onSelect("all")} />
        <Tile
          label={copy.sentiment}
          value={sentimentOf(counts, copy)}
          detail={avg || undefined}
          tone={counts.negative > counts.positive ? "negative" : "positive"}
          onClick={() => onSelect(counts.negative > counts.positive ? "negative" : "positive")}
        />
        <Tile label={copy.unanswered} value={fmt(counts.unanswered)} active={active === "unanswered"} tone="warn" onClick={() => onSelect("unanswered")} />
        <Tile label={copy.flagged} value={fmt(counts.flagged)} active={active === "flagged"} tone="warn" onClick={() => onSelect("flagged")} />
        <Tile label={copy.replied} value={fmt(counts.replied)} active={active === "replied"} onClick={() => onSelect("replied")} />
        <Tile label={copy.positiveLabel} value={fmt(counts.positive)} active={active === "positive"} tone="positive" onClick={() => onSelect("positive")} />
        <Tile label={copy.negativeLabel} value={fmt(counts.negative)} active={active === "negative"} tone="negative" onClick={() => onSelect("negative")} />
        <Tile label={copy.abusive} value={fmt(counts.abusive)} active={active === "abusive"} tone="negative" onClick={() => onSelect("abusive")} />
        <Tile label={copy.removed} value={fmt(counts.removed)} active={active === "removed"} onClick={() => onSelect("removed")} />
      </div>
    </div>
  );
}
