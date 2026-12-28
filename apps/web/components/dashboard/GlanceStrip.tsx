"use client";
import { useEffect, useState } from "react";
import Link from "next/link";
import { apiFetch } from "@/lib/api-rag";
import { fetchOverview, fetchTimeseries, type TimeseriesPoint } from "@/lib/api-analytics";
import { chartSlices, type ChartMetric } from "@/lib/dashboard-charts";
import { Donut, LineChart } from "@/components/dashboard/MiniCharts";
import ExpandChartButton from "@/components/dashboard/ExpandChartButton";
import ChartModal from "@/components/dashboard/ChartModal";
import { useI18n } from "@/lib/i18n/I18nProvider";

interface BizRow {
  id: string;
  name: string;
  reviews: number | null;
  rating: number | null;
}

export default function GlanceStrip() {
  const { t } = useI18n();
  const [biz, setBiz] = useState<BizRow[]>([]);
  const [totalReviews, setTotalReviews] = useState<number | null>(null);
  const [avgRating, setAvgRating] = useState<number | null>(null);
  const [postStats, setPostStats] = useState<{ total: number; published: number; scheduled: number; draft: number } | null>(null);
  const [reviewPoints, setReviewPoints] = useState<TimeseriesPoint[]>([]);
  const [chartMetric, setChartMetric] = useState<ChartMetric>("rating");
  const [activeChart, setActiveChart] = useState<"reviews" | "share" | null>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      // Per-business reviews + rating via each Google channel's overview.
      try {
        const chans = await apiFetch("/api/v1/channels?limit=100");
        const list = (Array.isArray(chans) ? chans : (chans?.channels ?? [])) as {
          id: string; display_name: string | null; platform?: string | null; status?: string | null;
        }[];
        const google = list.filter((c) => (c.platform ?? "").includes("google"));

        // Overall totals across every business. The rating uses the same
        // 30-day period as Analytics ("Reputation pulse" / "Location league")
        // so both screens show the same number for the same branch.
        try {
          const overall = await fetchOverview(30, null);
          if (overall && !cancelled) {
            setTotalReviews(overall.total_reviews);
            setAvgRating(overall.period?.avg_rating ?? overall.avg_rating);
          }
        } catch {
          /* leave */
        }
        try {
          const ts = await fetchTimeseries(30, null);
          if (!cancelled) setReviewPoints(ts ?? []);
        } catch {
          /* leave */
        }

        const rows: BizRow[] = [];
        await Promise.all(
          google.slice(0, 8).map(async (c) => {
            try {
              const o = await fetchOverview(30, c.id);
              if (o) {
                // Period rating (last 30 days) matches Analytics' "Location
                // league" so the same branch never shows two different stars.
                rows.push({ id: c.id, name: c.display_name ?? "Location", reviews: o.total_reviews, rating: o.period?.avg_rating ?? o.avg_rating });
              }
            } catch {
              /* skip */
            }
          }),
        );
        if (!cancelled) setBiz(rows);
      } catch {
        /* leave empty */
      }
    })();
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setInterval> | null = null;

    // The posts counter uses the /stats endpoint (list caps at 200 rows).
    // Re-fetch while the tab is visible so publishing/scheduling updates the
    // card without a full reload; hidden tabs are skipped to avoid polling.
    const loadStats = async () => {
      try {
        const data = (await apiFetch("/api/v1/posts/stats")) as {
          total: number; published: number; scheduled: number; draft: number;
        } | null;
        if (!cancelled && data) {
          setPostStats({ total: data.total, published: data.published, scheduled: data.scheduled, draft: data.draft });
        }
      } catch {
        /* keep last known values */
      }
    };

    const tick = () => {
      if (typeof document !== "undefined" && document.visibilityState !== "visible") return;
      void loadStats();
    };

    void tick();
    timer = setInterval(tick, 45_000);
    const onVisibility = () => {
      if (document.visibilityState === "visible") void loadStats();
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      cancelled = true;
      if (timer) clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, []);

  return (
    <div className="space-y-4">
    <section
      aria-label="Glance"
      className="overflow-hidden rounded-[12px] border border-ink/[0.07] bg-white shadow-[0_18px_40px_-32px_rgba(61,29,110,0.45)] dark:border-fog/[0.07] dark:bg-[#1d1636] dark:shadow-none"
    >
    <div className="flex flex-wrap items-center justify-between gap-2 border-b border-ink/[0.06] px-4 py-3 dark:border-fog/[0.06]">
      <div className="min-w-0">
        <p className="font-sans text-[9px] font-semibold uppercase tracking-[0.18em] text-ink/65 dark:text-fog/65">
          {t.dashboard.glance.snapshotTitle}
        </p>
        <p className="mt-0.5 text-[11.5px] text-ink/65 dark:text-fog/65">{t.dashboard.glance.snapshotHint}</p>
      </div>
      <Link
        href="/dashboard/analytics"
        className="inline-flex min-h-8 items-center gap-1 rounded-[8px] px-2.5 text-[11px] font-bold text-deep-violet outline-none transition hover:bg-deep-violet/[0.06] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-deep-violet dark:text-violet-soft dark:hover:bg-violet-soft/[0.08]"
      >
        {t.dashboard.glance.openAnalytics}
        <span aria-hidden>→</span>
      </Link>
    </div>
    <div className="grid grid-cols-2 gap-px bg-ink/[0.06] dark:bg-fog/[0.06] sm:grid-cols-3">
      <Link href="/dashboard/reviews" aria-label="Open reviews">
        <div className="h-full bg-white p-4 transition hover:bg-deep-violet/[0.03] dark:bg-[#1d1636] dark:hover:bg-violet-soft/[0.05]">
          <div className="flex items-center justify-between">
            <p className="font-sans text-[9px] font-semibold uppercase tracking-[0.18em] text-ink/65 dark:text-fog/65">{t.dashboard.glance.reviews}</p>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" className="h-5 w-5 text-deep-violet/70 dark:text-violet-soft/70" aria-hidden>
              <path d="m12 3 2.7 5.5 6 .9-4.35 4.25 1.03 6L12 16.8 6.62 19.65l1.03-6L3.3 9.4l6-.9L12 3Z" />
            </svg>
          </div>
          <p className="mt-1 font-display text-[44px] font-semibold leading-none tracking-[-0.04em] tabular-nums text-ink dark:text-fog sm:text-[52px]">{totalReviews ?? "-"}</p>
          <p className="mt-2 text-[11px] text-ink/65 dark:text-fog/65">
            {t.dashboard.glance.branches.replace("{count}", String(biz.length))}
          </p>
        </div>
      </Link>

      <div className="bg-white p-4 dark:bg-[#1d1636]">
        <div className="flex items-center justify-between">
          <p className="font-sans text-[9px] font-semibold uppercase tracking-[0.18em] text-ink/65 dark:text-fog/65">{t.dashboard.glance.avgRating}</p>
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" className="h-5 w-5 text-deep-violet/70 dark:text-violet-soft/70" aria-hidden>
            <path d="M4 17a8 8 0 1 1 16 0" />
            <path d="m12 17 3.5-4.5" />
            <circle cx="12" cy="17" r="1" fill="currentColor" stroke="none" />
          </svg>
        </div>
        <p className="mt-1 font-display text-[44px] font-semibold leading-none tracking-[-0.04em] tabular-nums text-ink dark:text-fog sm:text-[52px]">{avgRating != null ? avgRating.toFixed(1) : "-"}</p>
        <p className="mt-2 text-[11px] text-ink/65 dark:text-fog/65">
          {t.dashboard.glance.branches.replace("{count}", String(biz.length))} · {t.dashboard.glance.last30days}
        </p>
      </div>

      {/* Posts card — everything in one view */}
      <Link href="/dashboard/posts-media" aria-label="Open posts and media">
        <div className="h-full bg-white p-4 transition hover:bg-deep-violet/[0.03] dark:bg-[#1d1636] dark:hover:bg-violet-soft/[0.05]">
          <div className="flex items-center justify-between">
            <p className="font-sans text-[9px] font-semibold uppercase tracking-[0.18em] text-ink/65 dark:text-fog/65">{t.dashboard.glance.posts}</p>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" className="h-5 w-5 text-deep-violet/70 dark:text-violet-soft/70" aria-hidden>
              <rect x="3" y="4" width="18" height="17" rx="2" />
              <path d="M3 9h18M8 2v4M16 2v4" />
            </svg>
          </div>
          <p className="mt-1 font-display text-[44px] font-semibold leading-none tracking-[-0.04em] tabular-nums text-ink dark:text-fog sm:text-[52px]">{postStats ? postStats.total : "-"}</p>
          {postStats ? (
            <div className="mt-3 space-y-1.5">
              <div className="flex items-center justify-between text-[12px]">
                <span className="text-ink/65 dark:text-fog/65">{t.dashboard.glance.published}</span>
                <span className="font-bold text-ink dark:text-fog">{postStats.published}</span>
              </div>
              <div className="flex items-center justify-between text-[12px]">
                <span className="text-ink/65 dark:text-fog/65">{t.dashboard.glance.scheduled}</span>
                <span className="font-bold text-deep-violet dark:text-violet-soft">{postStats.scheduled}</span>
              </div>
              <div className="flex items-center justify-between text-[12px]">
                <span className="text-ink/65 dark:text-fog/65">{t.dashboard.glance.draft}</span>
                <span className="font-bold text-ink/60 dark:text-fog/60">{postStats.draft}</span>
              </div>
            </div>
          ) : (
            <p className="mt-2 text-[11px] text-ink/65 dark:text-fog/65">Loading…</p>
          )}
        </div>
      </Link>
      <div aria-hidden className="block bg-white sm:hidden dark:bg-[#1d1636]" />
    </div>
    </section>

    <section
      aria-label="Charts"
      className="grid grid-cols-1 gap-px overflow-hidden rounded-[12px] border border-ink/[0.07] bg-ink/[0.06] shadow-[0_18px_40px_-32px_rgba(61,29,110,0.45)] lg:grid-cols-2 dark:border-fog/[0.07] dark:bg-fog/[0.06] dark:shadow-none"
    >
      <div className="bg-white p-4 dark:bg-[#1d1636]">
        <div className="flex items-center justify-between">
          <p className="font-sans text-[9px] font-semibold uppercase tracking-[0.18em] text-ink/65 dark:text-fog/65">
            {t.dashboard.glance.reviews}
          </p>
          <div className="flex items-center gap-2">
            <span className="text-[11px] text-ink/65 dark:text-fog/65">{t.dashboard.glance.last30days}</span>
            <ExpandChartButton
              label={t.dashboard.glance.expandChart}
              onClick={() => setActiveChart("reviews")}
            />
          </div>
        </div>
        <LineChart
          points={reviewPoints.map((p) => ({
            label: new Date(`${p.date}T00:00:00`).toLocaleDateString(undefined, { month: "short", day: "numeric" }),
            value: p.reviews_count,
          }))}
          title={t.dashboard.glance.reviews}
          emptyLabel={t.dashboard.glance.noData}
          color="#3D1D6E"
        />
      </div>

      <div className="bg-white p-4 dark:bg-[#1d1636]">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p className="font-sans text-[9px] font-semibold uppercase tracking-[0.18em] text-ink/65 dark:text-fog/65">
            {t.dashboard.glance.locationShare}
            {chartMetric === "rating" ? ` · ${t.dashboard.glance.last30days}` : ""}
          </p>
          <div className="flex items-center gap-2">
            <div className="flex gap-1" role="group" aria-label={t.dashboard.glance.locationShare}>
              {(["rating", "reviews"] as const).map((metric) => (
                <button
                  key={metric}
                  type="button"
                  aria-pressed={chartMetric === metric}
                  onClick={() => setChartMetric(metric)}
                  className={`rounded-full px-2 py-1 text-[10px] font-bold transition focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-deep-violet ${
                    chartMetric === metric
                      ? "bg-deep-violet text-white"
                      : "bg-ink/[0.05] text-ink/65 dark:bg-fog/[0.08] dark:text-fog/65"
                  }`}
                >
                  {metric === "rating" ? t.dashboard.glance.byRating : t.dashboard.glance.byReviews}
                </button>
              ))}
            </div>
            <ExpandChartButton
              label={t.dashboard.glance.expandChart}
              onClick={() => setActiveChart("share")}
            />
          </div>
        </div>
        <Donut
          slices={chartSlices(biz, chartMetric)}
          title={t.dashboard.glance.locationShare}
          emptyLabel={t.dashboard.glance.noData}
          centerValue={
            chartMetric === "rating"
              ? avgRating != null
                ? avgRating.toFixed(1)
                : "-"
              : String(totalReviews ?? "-")
          }
          centerLabel={chartMetric === "rating" ? t.dashboard.glance.avgRating : t.dashboard.glance.reviews}
        />
      </div>
    </section>

    {activeChart === "reviews" && (
      <ChartModal
        title={t.dashboard.glance.reviews}
        description={t.dashboard.glance.reviewsTrendHelp}
        closeLabel={t.dashboard.glance.closeChart}
        onClose={() => setActiveChart(null)}
      >
        <LineChart
          points={reviewPoints.map((p) => ({
            label: new Date(`${p.date}T00:00:00`).toLocaleDateString(undefined, { month: "short", day: "numeric" }),
            value: p.reviews_count,
          }))}
          title={t.dashboard.glance.reviews}
          emptyLabel={t.dashboard.glance.noData}
          color="#3D1D6E"
          large
        />
      </ChartModal>
    )}

    {activeChart === "share" && (
      <ChartModal
        title={t.dashboard.glance.locationShare}
        description={t.dashboard.glance.shareChartHelp}
        closeLabel={t.dashboard.glance.closeChart}
        onClose={() => setActiveChart(null)}
      >
        <div className="mb-4 flex flex-wrap gap-2" role="group" aria-label={t.dashboard.glance.locationShare}>
          {(["rating", "reviews"] as const).map((metric) => (
            <button
              key={metric}
              type="button"
              aria-pressed={chartMetric === metric}
              onClick={() => setChartMetric(metric)}
              className={`rounded-full px-3 py-1.5 text-[11px] font-bold transition focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-deep-violet ${
                chartMetric === metric
                  ? "bg-deep-violet text-white"
                  : "bg-ink/[0.05] text-ink/65 dark:bg-fog/[0.08] dark:text-fog/65"
              }`}
            >
              {metric === "rating" ? t.dashboard.glance.byRating : t.dashboard.glance.byReviews}
            </button>
          ))}
        </div>
        <Donut
          slices={chartSlices(biz, chartMetric)}
          title={t.dashboard.glance.locationShare}
          emptyLabel={t.dashboard.glance.noData}
          centerValue={
            chartMetric === "rating"
              ? avgRating != null
                ? avgRating.toFixed(1)
                : "-"
              : String(totalReviews ?? "-")
          }
          centerLabel={chartMetric === "rating" ? t.dashboard.glance.avgRating : t.dashboard.glance.reviews}
          large
        />
      </ChartModal>
    )}
    </div>
  );
}
