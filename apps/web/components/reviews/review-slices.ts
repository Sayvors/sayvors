/** Single source of truth for review fact-card counts and their drill-down slices.
 *
 * Cards, breadcrumbs and the review list all call these predicates so a tile's
 * number can never disagree with the reviews shown when it is clicked.
 */

export type ReviewSliceKey =
  | "all"
  | "unanswered"
  | "flagged"
  | "replied"
  | "positive"
  | "neutral"
  | "negative"
  | "abusive"
  | "removed"
  | "edited";

export type ReviewSliceCounts = Record<ReviewSliceKey, number>;

/** Structural subset of a review row needed to classify it into a slice. */
export interface SliceableReview {
  rating: number;
  replied?: boolean;
  skipped?: boolean;
  removed?: boolean;
  edited?: boolean;
  abuseFlagged?: boolean;
}

export const REVIEW_SLICE_KEYS: ReviewSliceKey[] = [
  "all",
  "unanswered",
  "flagged",
  "replied",
  "positive",
  "neutral",
  "negative",
  "abusive",
  "removed",
  "edited",
];

/** Numeric cards rendered after the Total reviews and Overall sentiment tiles. */
export const CARD_SLICE_KEYS: ReviewSliceKey[] = [
  "unanswered",
  "flagged",
  "replied",
  "positive",
  "neutral",
  "negative",
  "abusive",
  "removed",
];

const SLICE_PREDICATES: Record<ReviewSliceKey, (r: SliceableReview) => boolean> = {
  all: (r) => !r.removed,
  unanswered: (r) => !r.removed && !r.replied && !r.skipped,
  flagged: (r) => !r.removed && !!r.skipped,
  replied: (r) => !r.removed && !!r.replied,
  positive: (r) => !r.removed && r.rating >= 4,
  neutral: (r) => !r.removed && r.rating === 3,
  negative: (r) => !r.removed && r.rating <= 2,
  abusive: (r) => !r.removed && !!r.abuseFlagged,
  removed: (r) => !!r.removed,
  edited: (r) => !r.removed && !!r.edited,
};

/**
 * Whether a row belongs to `key`. Every caller must pass the same review list
 * (live rows for all slices except `removed`, which needs the full list) so
 * counts and rendered rows stay identical.
 */
export function matchesSlice(key: ReviewSliceKey, r: SliceableReview): boolean {
  return SLICE_PREDICATES[key](r);
}

/** Counts for every card and every slice, from the same predicates. */
export function countSlices(reviews: SliceableReview[]): ReviewSliceCounts {
  return Object.fromEntries(
    REVIEW_SLICE_KEYS.map((key) => [key, reviews.filter((r) => matchesSlice(key, r)).length]),
  ) as ReviewSliceCounts;
}

/** Dominant sentiment bucket of the live reviews, or null when there are none. */
export function dominantSentiment(counts: ReviewSliceCounts): "positive" | "neutral" | "negative" | null {
  if (counts.all === 0) return null;
  const best = Math.max(counts.positive, counts.neutral, counts.negative);
  if (best === counts.positive) return "positive";
  if (best === counts.negative) return "negative";
  return "neutral";
}

/** Shared copy so a card's label and its breadcrumb label always agree. */
export const SLICE_COPY = {
  en: {
    labels: {
      all: "Total reviews",
      unanswered: "Unanswered",
      flagged: "Flagged",
      replied: "Replied",
      positive: "Positive",
      neutral: "Neutral",
      negative: "Negative",
      abusive: "Abusive",
      removed: "Removed",
      edited: "Edited",
    },
    sentiment: "Sentiment",
    sentimentMix: "Sentiment mix",
    noReviews: "No reviews yet",
    avg: "avg",
    mostlyLabel: "of",
  },
  ar: {
    labels: {
      all: "إجمالي التقييمات",
      unanswered: "بلا رد",
      flagged: "مُبلّغ عنها",
      replied: "تم الرد",
      positive: "إيجابية",
      neutral: "محايدة",
      negative: "سلبية",
      abusive: "مسيئة",
      removed: "محذوفة",
      edited: "مُعدّلة",
    },
    sentiment: "المشاعر العامة",
    sentimentMix: "توزيع المشاعر",
    noReviews: "لا تقييمات بعد",
    avg: "متوسط",
    mostlyLabel: "من",
  },
} as const;

export function sliceCopy(locale: string) {
  return locale === "ar" ? SLICE_COPY.ar : SLICE_COPY.en;
}
