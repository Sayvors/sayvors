"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";

import { GoogleReviewCompact, type GoogleReview } from "@/components/reviews/GoogleReviewCard";
import { fetchInsights, type ReviewInsight } from "@/lib/api-analytics";
import { useI18n } from "@/lib/i18n/I18nProvider";
import { queryKeys } from "@/lib/query-keys";

const LIMIT = 3;

/* Newest Google reviews across every location, using the same Google-style
 * card design as the Reviews page (compact variant). Three cards in a row on
 * wide screens, stacked on mobile. The card itself links to the reviews page. */

function toGoogleReview(insight: ReviewInsight): GoogleReview {
  return {
    id: insight.id,
    reviewer: insight.reviewer_name || "Google user",
    reviewerPhoto: insight.reviewer_photo_url ?? undefined,
    rating: insight.rating,
    comment: insight.review_text ?? "",
    createdAt: insight.created_at,
    locationName: "",
    replied: insight.replied,
    replyText: insight.published_reply_text ?? insight.reply_text ?? undefined,
    replyAt: insight.published_reply_at ?? insight.replied_at ?? undefined,
    sentiment: insight.sentiment,
  };
}

export default function LatestReviewsCard() {
  const { t, locale } = useI18n();
  const lr = t.dashboard.latestReviews;
  const latestQuery = useQuery({
    queryKey: queryKeys.reviews.latest(LIMIT),
    queryFn: () => fetchInsights({ limit: LIMIT }),
    staleTime: 60_000,
  });
  const items = latestQuery.data?.items ?? [];

  return (
    <section
      aria-labelledby="latest-reviews-title"
      className="mx-auto w-full max-w-5xl"
    >
      <header className="mb-3 flex items-center justify-between gap-3">
        <div className="flex min-w-0 items-center gap-2.5">
          <h2
            id="latest-reviews-title"
            className="truncate text-[14px] font-bold text-[var(--ui-ink)]"
          >
            {lr.title}
          </h2>
          <p className="hidden truncate text-[11.5px] text-[var(--ui-ink-2)] sm:block">
            {lr.subtitle}
          </p>
        </div>
        <Link
          href="/dashboard/reviews"
          className="inline-flex shrink-0 items-center gap-1 rounded-[8px] border border-[var(--ui-line)] px-2.5 py-1 text-[11px] font-semibold text-[var(--ui-ink)] outline-none transition hover:border-deep-violet/30 hover:text-deep-violet focus-visible:outline focus-visible:outline-[2px] focus-visible:outline-offset-2 focus-visible:outline-deep-violet"
        >
          {lr.viewAll}
          <span aria-hidden>→</span>
        </Link>
      </header>

      {latestQuery.isPending ? (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3" aria-hidden>
          {[0, 1, 2].map((i) => (
            <div key={i} className="h-40 animate-pulse rounded-lg border border-[var(--ui-line)] bg-[var(--ui-surface)]" />
          ))}
        </div>
      ) : latestQuery.isError ? (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--ui-line)] bg-[var(--ui-surface)] px-4 py-3">
          <p role="alert" className="text-[11.5px] font-semibold text-[var(--ui-ink-2)]">
            {lr.loadFailed}
          </p>
          <button
            type="button"
            onClick={() => void latestQuery.refetch()}
            className="rounded-[8px] border border-[var(--ui-line)] px-2.5 py-1 text-[11px] font-bold text-[var(--ui-ink)] outline-none transition hover:bg-[var(--ui-sunken)] focus-visible:outline focus-visible:outline-[2px] focus-visible:outline-offset-2 focus-visible:outline-deep-violet"
          >
            {t.common.retry}
          </button>
        </div>
      ) : items.length === 0 ? (
        <div className="flex flex-col items-center gap-1.5 rounded-lg border border-[var(--ui-line)] bg-[var(--ui-surface)] px-4 py-10 text-center">
          <p className="text-[13px] font-semibold text-[var(--ui-ink)]">{lr.emptyTitle}</p>
          <p className="text-[11.5px] text-[var(--ui-ink-2)]">{lr.emptyBody}</p>
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          {items.map((review) => (
            <GoogleReviewCompact
              key={review.id}
              review={toGoogleReview(review)}
              onOpen={() => {
                window.location.href = "/dashboard/reviews";
              }}
            />
          ))}
        </div>
      )}
    </section>
  );
}
