"use client";

import { useMemo } from "react";
import { useI18n } from "@/lib/i18n/I18nProvider";
import type { ComparisonSubject, SubjectReviews } from "@/lib/api-benchmark";

function latestReviewTime(reviews: SubjectReviews["reviews"]): string | null {
  if (!reviews || reviews.length === 0) return null;
  let latest = 0;
  for (const review of reviews) {
    if (!review?.time) continue;
    const value = new Date(review.time).getTime();
    if (Number.isFinite(value) && value > latest) latest = value;
  }
  return latest > 0 ? new Date(latest).toISOString() : null;
}

function daysAgo(iso: string | null): number | null {
  if (!iso) return null;
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return null;
  return Math.max(0, Math.round((Date.now() - then) / 86400000));
}

export default function ReviewMomentum({
  subjects,
  reviews,
  mainKey,
}: {
  subjects: ComparisonSubject[];
  reviews: SubjectReviews[];
  mainKey?: string | null;
  windowLabel?: string;
  reviewsLoading?: boolean;
}) {
  const { t } = useI18n();
  const b = t.benchmark;
  const c = t.benchmark.compare;
  const reviewsByKey = new Map(reviews.map((subject) => [subject.key, subject]));

  const rows = useMemo(
    () =>
      subjects
        .filter((subject) => subject.available)
        .map((subject) => {
          const reviewData = reviewsByKey.get(subject.key);
          const latest = latestReviewTime(reviewData?.reviews ?? []);
          const age = daysAgo(latest);
          const monthly = subject.metrics.reviews_last_month ?? null;
          const weekly = subject.metrics.reviews_last_week ?? null;
          let trend: "up" | "down" | "flat" | null = null;
          if (monthly != null && weekly != null && monthly > 0) {
            const monthlyPace = monthly / 30;
            const weeklyPace = weekly / 7;
            if (weeklyPace > 0 && monthlyPace > weeklyPace * 1.15) trend = "up";
            else if (weeklyPace > 0 && monthlyPace < weeklyPace * 0.85) trend = "down";
            else trend = "flat";
          }
          return { subject, latest, age, monthly, trend };
        }),
    [reviewsByKey, subjects],
  );

  if (rows.length === 0) return null;

  return (
    <section
      aria-labelledby="review-momentum-title"
      className="mt-4 rounded-[8px] border border-[var(--ui-line)] bg-white p-4 sm:p-5"
    >
      <header className="max-w-3xl">
        <h2 id="review-momentum-title" className="text-[12px] font-bold uppercase tracking-wide text-[#14101F]">
          {b.reviewMomentum || "Review momentum"}
        </h2>
        <p className="mt-1 text-[11px] leading-relaxed text-[#3B2D5E]">
          {b.reviewMomentumDesc || "How recently each business was reviewed and how fast reviews are arriving."}
        </p>
      </header>
      <ul className="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
        {rows.map(({ subject, latest, age, monthly, trend }) => {
          const own = subject.key === mainKey;
          const name = subject.name ?? subject.key;
          const velocity = monthly == null ? "—" : monthly;
          const trendArrow = trend === "up" ? "↑" : trend === "down" ? "↓" : trend === "flat" ? "→" : "";
          const trendColor =
            trend === "up" ? "text-[#116631]" : trend === "down" ? "text-[#B3123A]" : "text-[#6F6685]";
          return (
            <li
              key={subject.key}
              className={`rounded-[8px] border p-3 ${own ? "border-[#3D1D6E]/35 bg-[#FBF9FE]" : "border-[var(--ui-line)] bg-white"}`}
            >
              <p className="truncate text-[11px] font-bold text-[#14101F]" title={name}>{name}</p>
              <div className="mt-2 flex items-baseline gap-1.5">
                <span className="font-mono text-[20px] font-bold leading-none tabular-nums text-[#3D1D6E]">
                  {velocity}
                </span>
                <span className="text-[10px] font-semibold text-[#6F6685]">/ 30 days</span>
              </div>
              <div className="mt-2 flex items-center justify-between text-[10px]">
                <span className="text-[#3B2D5E]">{b.latestReview}</span>
                <span className="font-semibold text-[#14101F]">
                  {latest == null || age == null
                    ? b.noReviewsInPeriod
                    : age === 0
                      ? b.today
                      : b.daysAgo.replace("{n}", String(age))}
                </span>
              </div>
              {trendArrow ? (
                <p className={`mt-1 text-[9px] font-semibold ${trendColor}`}>
                  {trendArrow} {trend === "up" ? "Accelerating" : trend === "down" ? "Decelerating" : "Steady"}
                </p>
              ) : null}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
