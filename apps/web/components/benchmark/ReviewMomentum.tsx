"use client";

import { useMemo } from "react";
import { useI18n } from "@/lib/i18n/I18nProvider";
import type { ComparisonSubject, SubjectReviews } from "@/lib/api-benchmark";
import { axisTicks, niceMax } from "@/lib/chart-scale";
import { ChartEmpty, SvgGridLines, SvgYAxis } from "@/components/charts/ChartPrimitives";

const BUCKETS = 8;
const WEEK_MS = 7 * 86400000;
const COLORS = ["#3D1D6E", "#B0338A", "#FF4F6E", "#116631", "#8A6100", "#0B5CAD"];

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

/** Weekly review counts from the sampled reviews, oldest to newest. */
function weeklyCounts(reviews: SubjectReviews["reviews"]): number[] {
  const now = Date.now();
  const buckets = Array.from({ length: BUCKETS }, () => 0);
  if (!reviews) return buckets;
  for (const review of reviews) {
    if (!review?.time) continue;
    const value = new Date(review.time).getTime();
    if (!Number.isFinite(value)) continue;
    const ageWeeks = Math.floor((now - value) / WEEK_MS);
    if (ageWeeks < 0 || ageWeeks >= BUCKETS) continue;
    buckets[BUCKETS - 1 - ageWeeks] += 1;
  }
  return buckets;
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

  const reviewsByKey = new Map(reviews.map((subject) => [subject.key, subject]));

  const rows = useMemo(
    () =>
      subjects
        .filter((subject) => subject.available)
        .map((subject, index) => {
          const reviewData = reviewsByKey.get(subject.key);
          const latest = latestReviewTime(reviewData?.reviews ?? []);
          const age = daysAgo(latest);
          const monthly = subject.metrics.reviews_last_month ?? null;
          const weekly = subject.metrics.reviews_last_week ?? null;
          const counts = weeklyCounts(reviewData?.reviews ?? []);
          let trend: "up" | "down" | "flat" | null = null;
          if (monthly != null && weekly != null && monthly > 0) {
            const monthlyPace = monthly / 30;
            const weeklyPace = weekly / 7;
            if (weeklyPace > 0 && monthlyPace > weeklyPace * 1.15) trend = "up";
            else if (weeklyPace > 0 && monthlyPace < weeklyPace * 0.85) trend = "down";
            else trend = "flat";
          }
          const color = subject.key === mainKey ? COLORS[0] : COLORS[1 + (index % (COLORS.length - 1))];
          return { subject, latest, age, monthly, trend, counts, color };
        }),
    [reviewsByKey, subjects, mainKey],
  );

  const hasData = rows.some((row) => row.counts.some((count) => count > 0));
  const maxWeekly = Math.max(1, ...rows.flatMap((row) => row.counts));
  const ceiling = niceMax(maxWeekly);
  const W = 600;
  const H = 180;
  const PAD = 24;
  const PLOT_RIGHT = W - 48;
  const spanX = Math.max(BUCKETS - 1, 1);
  const spanY = Math.max(ceiling, 0.0001);
  const x = (index: number) => PAD + (index / spanX) * (PLOT_RIGHT - PAD);
  const y = (value: number) => H - PAD - (value / spanY) * (H - 2 * PAD);
  const axis = axisTicks(ceiling, 4).map((tick) => ({ value: tick.value, y: y(tick.value) }));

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

      {rows.length > 0 ? (
        <ul className="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {rows.map(({ subject, latest, age, monthly, trend }) => {
            const own = subject.key === mainKey;
            const name = subject.name ?? subject.key;
            const trendArrow = trend === "up" ? "↑" : trend === "down" ? "↓" : trend === "flat" ? "→" : "";
            const trendColor =
              trend === "up" ? "text-[#116631]" : trend === "down" ? "text-[#B3123A]" : "text-[#6F6685]";
            return (
              <li
                key={subject.key}
                className={`rounded-[8px] border p-3 ${own ? "border-[#3D1D6E]/35 bg-[#FBF9FE]" : "border-[var(--ui-line)] bg-white"}`}
              >
                <p className="truncate text-[11px] font-bold text-[#14101F]" title={name}>{name}</p>
                <div className="mt-1 flex items-baseline gap-1.5">
                  <span className="font-mono text-[18px] font-bold leading-none tabular-nums text-[#3D1D6E]">
                    {monthly ?? "—"}
                  </span>
                  <span className="text-[10px] font-semibold text-[#6F6685]">/ 30 days</span>
                </div>
                <div className="mt-1 flex items-center justify-between text-[10px]">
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
      ) : null}

      {!hasData ? (
        <ChartEmpty label={b.noReviewsInPeriod} className="mt-4 h-[180px]" />
      ) : (
        <>
          <svg
            viewBox={`0 0 ${W} ${H}`}
            className="mt-4 h-[180px] w-full"
            role="img"
            aria-label="Reviews per week by business"
          >
            <title>Reviews per week by business</title>
            <SvgGridLines ticks={axis} x1={PAD} x2={PLOT_RIGHT} />
            <SvgYAxis ticks={axis} x={PAD - 6} format={(value) => String(Math.round(value))} />
            {rows.map((row) => {
              const points = row.counts.map((value, index) => `${x(index).toFixed(1)},${y(value).toFixed(1)}`).join(" ");
              return (
                <polyline
                  key={row.subject.key}
                  fill="none"
                  stroke={row.color}
                  strokeWidth={row.subject.key === mainKey ? 3 : 2}
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  points={points}
                />
              );
            })}
          </svg>
          <div className="mt-1 flex justify-between text-[9px] text-[#6F6685]">
            <span>8 weeks ago</span>
            <span>Today</span>
          </div>
          <ul className="mt-3 flex flex-wrap gap-x-4 gap-y-2 border-t border-[var(--ui-line)] pt-3 text-[10px] text-[#3B2D5E]">
            {rows.map((row) => (
              <li key={row.subject.key} className="flex items-center gap-1.5">
                <span
                  aria-hidden
                  className="inline-block h-2 w-4 rounded-full"
                  style={{ background: row.color }}
                />
                <span className="font-semibold">{row.subject.name ?? row.subject.key}</span>
                {row.subject.key === mainKey ? (
                  <span className="text-[#3D1D6E]">(your business)</span>
                ) : null}
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}
