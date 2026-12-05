"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";

import { GoogleStars, ReviewAvatar } from "@/components/reviews/GoogleReviewCard";
import { fetchInsights, type ReviewInsight } from "@/lib/api-analytics";
import { useI18n } from "@/lib/i18n/I18nProvider";
import { queryKeys } from "@/lib/query-keys";

const LIMIT = 3;

/* Newest Google reviews across every location, Google-Business style: a
 * quiet white card, hairline rows, yellow stars and two lines of text.
 * Replaces the empty space left when there are no review tickets. */

function relativeTime(iso: string, dateLocale: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const diffMs = d.getTime() - Date.now();
  const abs = Math.abs(diffMs);
  const rtf = new Intl.RelativeTimeFormat(dateLocale, { numeric: "auto" });
  if (abs < 3_600_000) return rtf.format(Math.round(diffMs / 60_000), "minute");
  if (abs < 86_400_000) return rtf.format(Math.round(diffMs / 3_600_000), "hour");
  if (abs < 30 * 86_400_000) return rtf.format(Math.round(diffMs / 86_400_000), "day");
  return d.toLocaleDateString(dateLocale, { month: "short", day: "numeric" });
}

function Row({ review, dateLocale }: { review: ReviewInsight; dateLocale: string }) {
  const { t } = useI18n();
  const lr = t.dashboard.latestReviews;
  const name = review.reviewer_name || "Google user";
  return (
    <li className="px-4 py-3">
      <div className="flex items-start gap-2.5">
        <ReviewAvatar name={name} photoUrl={review.reviewer_photo_url} />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-baseline justify-between gap-x-2">
            <p className="truncate text-[12px] font-semibold text-[var(--ui-ink)]">
              {name}
            </p>
            <time
              dateTime={review.created_at}
              className="shrink-0 text-[10px] text-[var(--ui-ink-2)]"
            >
              {relativeTime(review.created_at, dateLocale)}
            </time>
          </div>
          <div className="mt-0.5 flex flex-wrap items-center gap-2">
            <GoogleStars rating={review.rating} size="h-3.5 w-3.5" />
            {review.replied ? (
              <span className="rounded-full bg-emerald-500/10 px-1.5 py-px text-[9.5px] font-bold text-emerald-700 dark:text-emerald-300">
                {lr.replied}
              </span>
            ) : (
              <Link
                href="/dashboard/reviews"
                className="rounded-[4px] border border-[var(--ui-line)] px-1.5 py-px text-[9.5px] font-bold text-deep-violet outline-none transition hover:bg-deep-violet/[0.06] focus-visible:outline focus-visible:outline-[2px] focus-visible:outline-offset-1 focus-visible:outline-deep-violet dark:text-violet-soft"
              >
                {lr.reply}
              </Link>
            )}
          </div>
          {review.review_text ? (
            <p className="mt-1 line-clamp-2 text-[11.5px] leading-relaxed text-[var(--ui-ink-2)]">
              {review.review_text}
            </p>
          ) : (
            <p className="mt-1 text-[11px] italic text-[var(--ui-ink-2)]/70">
              {lr.noText}
            </p>
          )}
        </div>
      </div>
    </li>
  );
}

export default function LatestReviewsCard() {
  const { t, locale } = useI18n();
  const lr = t.dashboard.latestReviews;
  const dateLocale = locale === "ar" ? "ar-SA" : "en-US";
  const latestQuery = useQuery({
    queryKey: queryKeys.reviews.latest(LIMIT),
    queryFn: () => fetchInsights({ limit: LIMIT }),
    staleTime: 60_000,
  });
  const items = latestQuery.data?.items ?? [];

  return (
    <section
      aria-labelledby="latest-reviews-title"
      className="overflow-hidden rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)]"
    >
      <header className="flex items-center justify-between gap-2 border-b border-[var(--ui-line)] px-4 py-2.5">
        <h2
          id="latest-reviews-title"
          className="text-[13px] font-bold text-[var(--ui-ink)]"
        >
          {lr.title}
        </h2>
        <Link
          href="/dashboard/reviews"
          className="inline-flex items-center gap-1 rounded-[8px] text-[11.5px] font-semibold text-deep-violet outline-none transition hover:underline focus-visible:outline focus-visible:outline-[2px] focus-visible:outline-offset-2 focus-visible:outline-deep-violet dark:text-violet-soft"
        >
          {lr.viewAll}
          <span aria-hidden>→</span>
        </Link>
      </header>

      {latestQuery.isPending ? (
        <div className="space-y-4 px-4 py-4" aria-hidden>
          {[0, 1, 2].map((i) => (
            <div key={i} className="flex items-start gap-3">
              <span className="h-8 w-8 shrink-0 animate-pulse rounded-full bg-[var(--ui-sunken)]" />
              <div className="min-w-0 flex-1 space-y-1.5">
                <span className="block h-2.5 w-32 animate-pulse rounded-full bg-[var(--ui-sunken)]" />
                <span className="block h-2 w-full animate-pulse rounded-full bg-[var(--ui-sunken)]" />
              </div>
            </div>
          ))}
        </div>
      ) : latestQuery.isError ? (
        <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3">
          <p role="alert" className="text-[11.5px] font-semibold text-[var(--ui-ink-2)]">
            {lr.loadFailed}
          </p>
          <button
            type="button"
            onClick={() => void latestQuery.refetch()}
            className="rounded-[8px] border border-[var(--ui-line)] px-2.5 py-1 text-[11px] font-bold text-[var(--ui-ink)] outline-none focus-visible:outline focus-visible:outline-[2px] focus-visible:outline-offset-2 focus-visible:outline-deep-violet"
          >
            {t.common.retry}
          </button>
        </div>
      ) : items.length === 0 ? (
        <div className="px-4 py-6 text-center">
          <p className="text-[12.5px] font-semibold text-[var(--ui-ink)]">{lr.emptyTitle}</p>
          <p className="mt-0.5 text-[11.5px] text-[var(--ui-ink-2)]">{lr.emptyBody}</p>
        </div>
      ) : (
        <ul className="divide-y divide-[var(--ui-line)]">
          {items.map((review) => (
            <Row key={review.id} review={review} dateLocale={dateLocale} />
          ))}
        </ul>
      )}
    </section>
  );
}
