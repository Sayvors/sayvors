"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";

import { GoogleStars, ReviewAvatar } from "@/components/reviews/GoogleReviewCard";
import { fetchInsights, type ReviewInsight } from "@/lib/api-analytics";
import { useI18n } from "@/lib/i18n/I18nProvider";
import { queryKeys } from "@/lib/query-keys";

const LIMIT = 3;

/* Newest Google reviews across every location, Google-Business style. On a
 * wide dashboard the three read as one row of quiet tiles instead of three
 * stretched full-width lines; on a phone they stack. */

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

function StarIcon({ className = "h-3.5 w-3.5" }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="currentColor" aria-hidden className={className}>
      <path d="M12 2l3.09 6.26L22 9.27l-5 4.87 1.18 6.88L12 17.77l-6.18 3.25L7 14.14 2 9.27l6.91-1.01z" />
    </svg>
  );
}

function Tile({
  review,
  dateLocale,
}: {
  review: ReviewInsight;
  dateLocale: string;
}) {
  const { t } = useI18n();
  const lr = t.dashboard.latestReviews;
  const name = review.reviewer_name || "Google user";
  return (
    <li className="flex min-w-0 flex-col border-t border-[var(--ui-line)] p-4 first:border-t-0 xl:border-s xl:border-t-0 xl:first:border-s-0">
      <div className="flex items-center gap-2.5">
        <ReviewAvatar name={name} photoUrl={review.reviewer_photo_url} />
        <div className="min-w-0 flex-1">
          <p
            dir="auto"
            className="truncate text-[12.5px] font-semibold text-[var(--ui-ink)]"
          >
            {name}
          </p>
          <time
            dateTime={review.created_at}
            className="block text-[10px] text-[var(--ui-ink-2)]"
          >
            {relativeTime(review.created_at, dateLocale)}
          </time>
        </div>
      </div>

      <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
        <GoogleStars rating={review.rating} size="h-3.5 w-3.5" />
        {review.replied ? (
          <span className="rounded-full bg-emerald-500/10 px-2 py-0.5 text-[9.5px] font-bold text-emerald-700 dark:text-emerald-300">
            {lr.replied}
          </span>
        ) : (
          <Link
            href="/dashboard/reviews"
            className="rounded-[4px] border border-[var(--ui-line)] px-2 py-0.5 text-[9.5px] font-bold text-deep-violet outline-none transition hover:bg-deep-violet/[0.06] focus-visible:outline focus-visible:outline-[2px] focus-visible:outline-offset-1 focus-visible:outline-deep-violet dark:text-violet-soft"
          >
            {lr.reply}
          </Link>
        )}
      </div>

      {review.review_text ? (
        <p
          dir="auto"
          className="mt-2 line-clamp-3 flex-1 break-words text-[11.5px] leading-relaxed text-[var(--ui-ink-2)]"
        >
          {review.review_text}
        </p>
      ) : (
        <p className="mt-2 flex-1 text-[11px] italic text-[var(--ui-ink-2)]/70">
          {lr.noText}
        </p>
      )}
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
      className="overflow-hidden rounded-[12px] border border-[var(--ui-line)] bg-[var(--ui-surface)] shadow-[0_1px_2px_rgba(20,16,31,0.04)]"
    >
      <header className="flex items-center justify-between gap-3 border-b border-[var(--ui-line)] px-4 py-3">
        <div className="flex min-w-0 items-center gap-2.5">
          <span
            aria-hidden
            className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-amber-400/15 text-amber-500"
          >
            <StarIcon />
          </span>
          <div className="min-w-0">
            <h2
              id="latest-reviews-title"
              className="truncate text-[13px] font-bold text-[var(--ui-ink)]"
            >
              {lr.title}
            </h2>
            <p className="truncate text-[10.5px] text-[var(--ui-ink-2)]">
              {lr.subtitle}
            </p>
          </div>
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
        <div className="grid gap-0 xl:grid-cols-3" aria-hidden>
          {[0, 1, 2].map((i) => (
            <div
              key={i}
              className="border-t border-[var(--ui-line)] p-4 first:border-t-0 xl:border-s xl:border-t-0 xl:first:border-s-0"
            >
              <div className="flex items-center gap-2.5">
                <span className="h-8 w-8 shrink-0 animate-pulse rounded-full bg-[var(--ui-sunken)]" />
                <div className="min-w-0 flex-1 space-y-1.5">
                  <span className="block h-2.5 w-28 animate-pulse rounded-full bg-[var(--ui-sunken)]" />
                  <span className="block h-2 w-16 animate-pulse rounded-full bg-[var(--ui-sunken)]" />
                </div>
              </div>
              <span className="mt-2 block h-2 w-full animate-pulse rounded-full bg-[var(--ui-sunken)]" />
              <span className="mt-1.5 block h-2 w-4/5 animate-pulse rounded-full bg-[var(--ui-sunken)]" />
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
            className="rounded-[8px] border border-[var(--ui-line)] px-2.5 py-1 text-[11px] font-bold text-[var(--ui-ink)] outline-none transition hover:bg-[var(--ui-sunken)] focus-visible:outline focus-visible:outline-[2px] focus-visible:outline-offset-2 focus-visible:outline-deep-violet"
          >
            {t.common.retry}
          </button>
        </div>
      ) : items.length === 0 ? (
        <div className="flex flex-col items-center gap-1.5 px-4 py-8 text-center">
          <span
            aria-hidden
            className="flex h-9 w-9 items-center justify-center rounded-full bg-[var(--ui-sunken)] text-[var(--ui-ink-2)]"
          >
            <StarIcon className="h-4 w-4" />
          </span>
          <p className="text-[12.5px] font-semibold text-[var(--ui-ink)]">{lr.emptyTitle}</p>
          <p className="text-[11.5px] text-[var(--ui-ink-2)]">{lr.emptyBody}</p>
        </div>
      ) : (
        <ul className="grid grid-cols-1 xl:grid-cols-3">
          {items.map((review) => (
            <Tile key={review.id} review={review} dateLocale={dateLocale} />
          ))}
        </ul>
      )}
    </section>
  );
}
