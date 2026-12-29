"use client";

import { useMemo, useState, type ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { queryKeys } from "@/lib/query-keys";
import Link from "next/link";
import { apiFetch } from "@/lib/api-rag";
import { dedupeBusinesses } from "@/lib/channel-identity";
import { GBP_DASHBOARD_URL } from "@/lib/google-links";
import {
  fetchOverview,
  fetchInsights,
  fetchTimeseries,
  type Overview,
} from "@/lib/api-analytics";
import MessagingSection from "@/components/analytics/MessagingSection";
import { MetricChart, RatingDistribution } from "@/components/analytics/Charts";
import PulseCards from "@/components/analytics/PulseCards";
import RatingMovementSection from "@/components/analytics/RatingMovementSection";
import PlanRequiredCard from "@/components/billing/PlanRequiredCard";
import { isEntitlementError } from "@/lib/entitlements";
import type { PresenceData } from "@/components/analytics/PresenceSection";
import { useI18n } from "@/lib/i18n/I18nProvider";

/* The Overview tab: controls + messaging rollup cards + Google reviews KPIs,
 * charts and the review inbox. Lives in components/ because the page file
 * was getting too big — the shell in app/dashboard/analytics/page.tsx just
 * picks tabs now.
 *
 * Theme: the Team page's flat system. The .team-ui ancestor (which defines
 * the --ui-* vars and paints the #F5F5F5 page) lives on the analytics shell;
 * this panel and everything it renders consume the vars. Three colours only:
 * ink, surface, sunken — status by weight and inversion, never by hue. */

const RANGES = [7, 30, 90] as const;

function formatDuration(seconds: number | null | undefined, units: {
  minutes: string; hours: string; days: string;
}): string {
  if (seconds == null) return "—";
  if (seconds < 3600) return units.minutes.replace("{value}", String(Math.round(seconds / 60)));
  if (seconds < 86400) return units.hours.replace("{value}", String(Math.round(seconds / 3600)));
  return units.days.replace("{value}", String(Math.round(seconds / 86400)));
}

/** FACT-8: median and spread for review replies, not a misleading average. */
function ResponseTimeCard({ responseTime }: {
  responseTime: NonNullable<Overview["response_time"]>;
}) {
  const { t } = useI18n();
  const k = t.analytics.kpis;
  if (!responseTime || responseTime.sample_size === 0) return null;

  return (
    <section className="ui-card p-4 sm:p-5" aria-label={k.responseSla}>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="text-[13px] font-bold text-[var(--ui-text)]">{k.responseSla}</h3>
        <span className="text-[11px] text-[var(--ui-ink-2)]">
          {k.responseSlaSub.replace("{n}", String(responseTime.sample_size))}
        </span>
      </div>
      <div className="mt-3 flex flex-wrap gap-6">
        <div>
          <p className="text-[10px] uppercase tracking-wide text-[var(--ui-ink-2)]">{k.responseMedian}</p>
          <p className="font-display text-[22px] font-bold text-[var(--ui-text)]">
            {formatDuration(responseTime.median_seconds, k)}
          </p>
        </div>
        <div>
          <p className="text-[10px] uppercase tracking-wide text-[var(--ui-ink-2)]">{k.responseP90}</p>
          <p className="font-display text-[22px] font-bold text-[var(--ui-text)]">
            {formatDuration(responseTime.p90_seconds, k)}
          </p>
        </div>
      </div>
      <div className="mt-4 space-y-1.5">
        {responseTime.buckets.map((bucket) => (
          <div key={bucket.key} className="flex items-center gap-2 text-[11px]">
            <span className="w-28 shrink-0 text-[var(--ui-ink-2)]">
              {k[`bucket_${bucket.key}` as keyof typeof k] as string}
            </span>
            <span className="h-2 flex-1 overflow-hidden rounded-full bg-[var(--ui-sunken)]">
              <span className="block h-full bg-[#3D1D6E]" style={{ width: `${bucket.pct}%` }} />
            </span>
            <span className="w-12 shrink-0 text-right font-semibold text-[var(--ui-text)]">{bucket.pct}%</span>
          </div>
        ))}
      </div>
      <p className="mt-3 text-[10.5px] leading-relaxed text-[var(--ui-ink-2)]" title={k.responseAvgNote}>
        {k.responseAvgNote}
        {responseTime.truncated ? ` ${k.responseTruncated.replace("{n}", String(responseTime.sample_size))}` : ""}
      </p>
    </section>
  );
}

export default function OverviewPanel({ leading }: { leading?: ReactNode } = {}) {
  const { t, locale } = useI18n();
  const queryClient = useQueryClient();
  const [days, setDays] = useState<number>(30);
  const [channelId, setChannelId] = useState<string | null>(null);
  const [refreshToken, setRefreshToken] = useState(0);
  // Messaging section reports back once its fetch settles, so the empty
  // state below waits for it — a WhatsApp-only tenant has no reviews but
  // plenty to show. null = still unknown.
  const [messagingHasData, setMessagingHasData] = useState<boolean | null>(null);

  // Channels (Google) + derived label/listing maps.
  const channelsQuery = useQuery({
    queryKey: queryKeys.analytics.channels(),
    queryFn: async () => {
      const data = await apiFetch("/api/v1/channels");
      const google = dedupeBusinesses(
        (data.channels ?? []).filter(
          (c: { platform: string }) => c.platform === "google_reviews"
        )
      );
      const channels = google.map((c: {
        id: string;
        display_name: string | null;
        place_id?: string | null;
        maps_url?: string | null;
      }) => ({
        id: c.id,
        label: c.display_name ?? "Google Business",
        placeId: c.place_id ?? null,
        mapsUrl: c.maps_url ?? null,
      }));
      const labelMap: Record<string, string> = {};
      for (const c of google as { id: string; display_name: string | null }[]) {
        if (c.id) labelMap[c.id] = c.display_name ?? "Google Business";
      }
      return { channels, labelMap };
    },
    staleTime: 5 * 60 * 1000,
  });
  const channels = channelsQuery.data?.channels ?? [];
  const channelLabels = channelsQuery.data?.labelMap ?? {};

  // Overview + timeseries (refetch on days/channel/refresh).
  const overviewQuery = useQuery({
    queryKey: queryKeys.analytics.overview(days, channelId ?? "all"),
    queryFn: async () => {
      const [o, pts] = await Promise.all([
        fetchOverview(days, channelId),
        fetchTimeseries(days, channelId),
      ]);
      return { overview: o, points: pts };
    },
    staleTime: 30 * 1000,
  });
  const overview = overviewQuery.data?.overview ?? null;
  const points = overviewQuery.data?.points ?? [];
  const editsQuery = useQuery({
    queryKey: ["analytics", "review-edits", days, channelId ?? "all"],
    queryFn: () =>
      fetchInsights({ edited: true, channelId, limit: 4 }),
    staleTime: 30 * 1000,
  });
  const edits = editsQuery.data?.items ?? [];
  const loading = channelsQuery.isPending || overviewQuery.isPending;
  const error = overviewQuery.isError && !overviewQuery.data;
  const overviewEntitlement = isEntitlementError(overviewQuery.error)
    ? overviewQuery.error
    : null;

  // Google presence snapshot from the native performance rollups. No second
  // provider profile is involved; the selected branch supplies its Maps link.
  const presence = useMemo<PresenceData | null>(() => {
    if (channels.length === 0) return null;
    const sum = (values: Array<number | undefined>): number =>
      values.reduce<number>((acc, value) => acc + (Number(value) || 0), 0);
    const selected = channelId
      ? channels.find((c) => c.id === channelId) ?? null
      : null;
    const branchCount = channelId ? 1 : channels.length;
    return {
      listingName:
        selected?.label ??
        (channels.length > 1
          ? t.analytics.allBusinesses(channels.length)
          : channels[0]?.label ?? "Google Business"),
      windowLabel: t.analytics.pulse.lastDays(days),
      searchViews: sum(points.map((p) => p.impressions_search)),
      mapViews: sum(points.map((p) => p.impressions_maps)),
      websiteClicks: sum(points.map((p) => p.website_clicks)),
      directionRequests: sum(points.map((p) => p.direction_requests)),
      phoneCalls: sum(points.map((p) => p.call_clicks)),
      totalReviews: overview?.total_reviews ?? 0,
      averageRating: overview?.avg_rating ?? 0,
      mapsUrl: selected?.mapsUrl ?? null,
      placeId: selected?.placeId ?? null,
      branchCount,
    };
  }, [channels, channelId, days, overview, points, t]);

  const hasData = !!overview && overview.total_reviews > 0;
  const hasPresence = !!presence;
  const rangeBtn = (active: boolean) =>
    `rounded-[8px] px-2.5 py-1 text-[11px] font-semibold outline-none transition focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-[var(--ui-ink)] ${
      active
        ? "bg-[#3D1D6E] text-[var(--ui-on-ink)]"
        : "text-[var(--ui-ink-2)] hover:text-[var(--ui-text)]"
    }`;

  return (
    <div className="h-full overflow-y-auto px-4 pb-4 sm:px-6 sm:pb-6">
      {/* Controls */}
      <div className="mb-4 flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-center sm:justify-between">
        {leading ? <div className="min-w-0">{leading}</div> : <span />}
        <div className="flex flex-wrap items-center gap-2">
        {channels.length > 1 && (
            <select
              value={channelId ?? ""}
              onChange={(e) => {
                setChannelId(e.target.value || null);
              }}
              aria-label={t.dashboard.glance.filterByLocation}
              className="h-8 w-full rounded-[8px] border border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-2 text-[12px] text-[var(--ui-text)] outline-none transition focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-[var(--ui-ink)] sm:w-auto"
            >
              <option value="">{t.nav.allLocations}</option>
              {channels.map((c) => (
                <option key={c.id} value={c.id}>{c.label}</option>
              ))}
            </select>
          )}
          <div className="flex rounded-[8px] bg-[var(--ui-sunken)] p-0.5" role="group" aria-label={t.dashboard.glance.timeRange}>
            {RANGES.map((r) => (
              <button
                key={r}
                onClick={() => {
                  setDays(r);
                }}
                aria-pressed={days === r}
                className={rangeBtn(days === r)}
              >
                {t.analytics.rangeDaysShort(r)}
              </button>
            ))}
          </div>
        </div>
      </div>

      {/* Messages & response speed — WhatsApp / IG / FB, from the rollup table.
          Independent of the Google data below; hides itself when empty. */}
      {!error && (
        <MessagingSection days={days} refreshToken={refreshToken} onHasData={setMessagingHasData} />
      )}

      {error && !loading ? (
        overviewEntitlement ? (
          <div className="ui-card p-4">
            <PlanRequiredCard
              feature={overviewEntitlement.feature ?? "analytics"}
              compact
            />
          </div>
        ) : (
          <div className="ui-card flex flex-col items-center gap-3 py-16 text-center">
            <p className="text-[13px] font-semibold text-[var(--ui-ink-2)]">{t.analytics.overviewLoadError}</p>
            <p className="text-[11px] text-[var(--ui-ink-2)]">{t.analytics.overviewLoadHint}</p>
            <button
              onClick={() => {
                void queryClient.invalidateQueries({ queryKey: ["analytics"] });
                setRefreshToken((t) => t + 1);
              }}
              className="ui-btn bg-[#3D1D6E] px-4 py-2 text-[12px] font-semibold text-[var(--ui-on-ink)]"
            >
              {t.common.retry}
            </button>
          </div>
        )
      ) : !hasData && !hasPresence && messagingHasData === false && !loading ? (
        /* Empty state — no reviews and no connected listing */
        <div className="ui-card flex flex-col items-center gap-3 py-16 text-center">
          <div className="flex h-12 w-12 items-center justify-center rounded-[8px] bg-[#3D1D6E] text-[var(--ui-on-ink)]">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" className="h-6 w-6" aria-hidden>
              <path d="M21 21H5a2 2 0 01-2-2V5a2 2 0 012-2h14a2 2 0 012 2v16z" strokeLinecap="round" strokeLinejoin="round" />
              <path d="M7 14l3-3 2 2 4-5" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </div>
          <p className="text-[14px] font-bold text-[var(--ui-text)]">{t.analytics.noReviewDataTitle}</p>
          <p className="max-w-sm text-[12px] text-[var(--ui-ink-2)]">
            {t.analytics.noReviewDataHint}
          </p>
          <Link
            href="/dashboard/channels"
            className="ui-btn mt-1 bg-[#3D1D6E] px-4 py-2 text-[12px] font-semibold text-[var(--ui-on-ink)]"
          >
            {t.nav.connectChannel}
          </Link>
        </div>
      ) : (
        <div className="space-y-4 sm:space-y-5">
          {/* Reputation pulse + who is waiting: the two decision cards. */}
          <PulseCards days={days} channelId={channelId} />
          <RatingMovementSection
            channelId={channelId}
            periodDelta={overview?.period?.rating_delta ?? null}
            days={days}
          />
          {overview?.response_time && (
            <ResponseTimeCard responseTime={overview.response_time} />
          )}

          {edits.length > 0 && (
            <div className="ui-card p-4 sm:p-5">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <h3 className="text-[13px] font-bold text-[var(--ui-text)]">{t.analytics.reviewEditsTitle}</h3>
                  <p className="mt-0.5 text-[11px] text-[var(--ui-ink-2)]">
                    {t.analytics.reviewEditsLine(edits.length)}
                  </p>
                </div>
                <Link
                  href="/dashboard/reviews?tab=edited"
                  className="text-[12px] font-semibold text-[var(--ui-text)] underline underline-offset-2"
                >
                  {t.analytics.openEdits}
                </Link>
              </div>
              <ul className="mt-3 divide-y divide-[var(--ui-line)]">
                {edits.map((edit) => {
                  const delta =
                    edit.previous_rating != null
                      ? edit.rating - edit.previous_rating
                      : null;
                  return (
                    <li key={edit.id} className="py-2.5 first:pt-0 last:pb-0">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="text-[12px] font-semibold text-[var(--ui-text)]">
                          {edit.reviewer_name ?? t.dashboard.glance.googleReviewer}
                        </span>
                        <span
                          className={`text-[12px] font-bold tabular-nums ${
                            delta == null
                              ? "text-[var(--ui-ink-2)]"
                              : delta < 0
                                ? "text-[#B42318]"
                                : delta > 0
                                  ? "text-[#0B6B47]"
                                  : "text-[var(--ui-ink-2)]"
                          }`}
                        >
                          {edit.previous_rating != null
                            ? `${edit.previous_rating.toFixed(1)} → ${edit.rating.toFixed(1)}`
                            : `Rated ${edit.rating.toFixed(1)}`}
                        </span>
                      </div>
                      <p dir="auto" className="mt-0.5 line-clamp-1 text-[11.5px] text-[var(--ui-ink-2)]">
                        {edit.review_text || t.dashboard.glance.noWrittenComment}
                      </p>
                    </li>
                  );
                })}
              </ul>
            </div>
          )}

          {presence && (
            <section className="ui-card flex flex-wrap items-center justify-between gap-3 p-4 sm:p-5">
              <div className="min-w-0">
                <h3 className="text-[13px] font-bold text-[var(--ui-text)]">{t.analytics.presence.title}</h3>
                <p className="mt-0.5 text-[11px] text-[var(--ui-ink-2)]">
                  {t.analytics.presence.acquisitionSummary}
                </p>
                <p className="mt-2 text-[11px] text-[var(--ui-ink-2)]">
                  {presence.searchViews.toLocaleString(locale)} {t.analytics.presence.searchViews.toLowerCase()} · {presence.mapViews.toLocaleString(locale)} {t.analytics.presence.mapViews.toLowerCase()} · {presence.websiteClicks.toLocaleString(locale)} {t.analytics.presence.websiteClicks.toLowerCase()}
                </p>
              </div>
              <Link
                href="/dashboard/analytics?tab=growth"
                className="ui-btn shrink-0 rounded-[8px] bg-[#3D1D6E] px-3 py-2 text-[11px] font-bold text-[var(--ui-on-ink)]"
              >
                {t.analytics.presence.viewGrowthDetails}
              </Link>
            </section>
          )}
          {hasData && (
            <section aria-label={t.analytics.charts.activityOverTime}>
              <div className="grid grid-cols-1 gap-5 sm:gap-6 lg:grid-cols-3">
                <div className="lg:col-span-2">
                  {loading ? (
                    <div className="h-48 animate-pulse rounded-[8px] bg-[var(--ui-sunken)] sm:h-72" aria-hidden />
                  ) : (
                    <MetricChart
                      points={points}
                      source={t.analytics.pulse.connectedReviewChannels}
                      sourceDetail={t.analytics.pulse.lastDays(days)}
                      sourceHref={channels.length > 0 ? GBP_DASHBOARD_URL : undefined}
                      sourceLinkLabel={t.analytics.pulse.openGbpDashboard}
                    />
                  )}
                </div>
                <div className="ui-card p-4 sm:p-5">
                  <h3 className="mb-3 text-[13px] font-bold text-[var(--ui-text)]">{t.analytics.charts.ratingDistribution}</h3>
                  {loading ? (
                    <div className="flex items-center gap-4" aria-hidden>
                      <div className="h-36 w-36 shrink-0 animate-pulse rounded-full bg-[var(--ui-sunken)]" />
                      <div className="w-full space-y-2">
                        {[0, 1, 2, 3, 4].map((i) => (
                          <div key={i} className="h-2.5 animate-pulse rounded-full bg-[var(--ui-sunken)]" style={{ width: `${90 - i * 12}%` }} />
                        ))}
                      </div>
                    </div>
                  ) : (
                    overview && (
                      <RatingDistribution
                        distribution={overview.rating_distribution}
                        total={overview.total_reviews}
                        averageRating={overview.avg_rating}
                        size={132}
                      />
                    )
                  )}
                </div>
              </div>
            </section>
          )}
        </div>
      )}
    </div>
  );
}
