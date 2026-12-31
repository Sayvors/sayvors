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

/** Counts for every card and every toolbar tab, from the same predicates. */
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

/** Shared copy so a card's label, breadcrumb label and list description agree. */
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
    descriptions: {
      all: "All live reviews across the selected branches.",
      unanswered: "Live reviews with no reply and not flagged for human review.",
      flagged: "Live reviews skipped and flagged for human review.",
      replied: "Live reviews that already have a published reply.",
      positive: "Live reviews rated 4 or 5 stars.",
      neutral: "Live reviews rated 3 stars.",
      negative: "Live reviews rated 1 or 2 stars.",
      abusive: "Live reviews flagged as abusive.",
      removed: "Reviews removed from the live set.",
      edited: "Live reviews whose reply was edited.",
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
    descriptions: {
      all: "جميع التقييمات النشطة في الفروع المحددة.",
      unanswered: "تقييمات نشطة بلا رد وغير مُبلّغ عنها للمراجعة البشرية.",
      flagged: "تقييمات نشطة تم تجاوزها وإبلاغ عنها للمراجعة البشرية.",
      replied: "تقييمات نشطة تم الرد عليها بالفعل.",
      positive: "تقييمات نشطة بتقييم 4 أو 5 نجوم.",
      neutral: "تقييمات نشطة بتقييم 3 نجوم.",
      negative: "تقييمات نشطة بتقييم نجمة أو نجمتين.",
      abusive: "تقييمات نشطة مُبلّغ عنها كمسيئة.",
      removed: "تقييمات محذوفة من القائمة النشطة.",
      edited: "تقييمات نشطة تم تعديل الرد عليها.",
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
