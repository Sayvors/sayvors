"use client";
import { useEffect, useState } from "react";
import Link from "next/link";
import { apiFetch } from "@/lib/api-rag";
import { fetchOverview, fetchTimeseries, type TimeseriesPoint } from "@/lib/api-analytics";
import { fetchLeads } from "@/lib/api-leads";
import { chartSlices, type ChartMetric } from "@/lib/dashboard-charts";
import { connectedMessagingPlatforms } from "@/lib/glance-platforms";
import { Donut, LineChart } from "@/components/dashboard/MiniCharts";
import ExpandChartButton from "@/components/dashboard/ExpandChartButton";
import ChartModal from "@/components/dashboard/ChartModal";
import PlanRequiredCard from "@/components/billing/PlanRequiredCard";
import { useFeatureEnabled } from "@/lib/use-feature";
import { useI18n } from "@/lib/i18n/I18nProvider";

interface ChannelRow {
  id: string;
  platform: string;
  name: string;
  status: string;
}

interface BizRow {
  id: string;
  name: string;
  reviews: number | null;
  rating: number | null;
}

const platformConfig = [
  { key: "whatsapp", label: "WhatsApp", bg: "bg-emerald-500/10", text: "text-emerald-600", border: "border-emerald-500/20" },
  { key: "instagram", label: "Instagram", bg: "bg-violet-500/10", text: "text-violet-400", border: "border-violet-500/20" },
  { key: "facebook", label: "Facebook", bg: "bg-blue-500/10", text: "text-blue-400", border: "border-blue-500/20" },
] as const;

function PlatformIcon({ name }: { name: string }) {
  const icons: Record<string, React.ReactElement> = {
    whatsapp: (
      <svg viewBox="0 0 24 24" fill="currentColor" className="h-4 w-4">
        <path d="M17.472 14.382c-.297-.149-1.758-.867-2.03-.967-.273-.099-.471-.148-.67.15-.197.297-.767.966-.94 1.164-.173.199-.347.223-.644.075-.297-.15-1.255-.463-2.39-1.475-.883-.788-1.48-1.761-1.653-2.059-.173-.297-.018-.458.13-.606.134-.133.298-.347.446-.52.149-.174.198-.298.298-.497.099-.198.05-.371-.025-.52-.075-.149-.669-1.612-.916-2.207-.242-.579-.487-.5-.669-.51-.173-.008-.371-.01-.57-.01-.198 0-.52.074-.792.372-.272.297-1.04 1.016-1.04 2.479 0 1.462 1.065 2.875 1.213 3.074.149.198 2.096 3.2 5.077 4.487.709.306 1.262.489 1.694.625.712.227 1.36.195 1.871.118.571-.085 1.758-.719 2.006-1.413.248-.694.248-1.289.173-1.413-.074-.124-.272-.198-.57-.347m-5.421 7.403h-.004a9.87 9.87 0 0 1-5.031-1.378l-.361-.214-3.741.982.998-3.648-.235-.374a9.86 9.86 0 0 1-1.51-5.26c.001-5.45 4.436-9.884 9.888-9.884 2.64 0 5.122 1.03 6.988 2.898a9.825 9.825 0 0 1 2.893 6.994c-.003 5.45-4.437 9.884-9.885 9.884m8.413-18.297A11.815 11.815 0 0 0 12.05 0C5.495 0 .16 5.335.157 11.892c0 2.096.547 4.142 1.588 5.945L.057 24l6.305-1.654a11.882 11.882 0 0 0 5.683 1.448h.005c6.554 0 11.89-5.335 11.893-11.893a11.821 11.821 0 0 0-3.48-8.413Z" />
      </svg>
    ),
    instagram: (
      <svg viewBox="0 0 24 24" fill="currentColor" className="h-4 w-4">
        <path d="M12 0C8.74 0 8.333.015 7.053.072 5.775.132 4.905.333 4.14.63c-.789.306-1.459.717-2.126 1.384S.935 3.35.63 4.14C.333 4.905.132 5.775.072 7.053.012 8.333 0 8.74 0 12s.015 3.667.072 4.947c.06 1.277.261 2.148.558 2.913.306.788.718 1.459 1.384 2.126.667.666 1.336 1.079 2.126 1.384.766.296 1.636.499 2.913.558C8.333 23.988 8.74 24 12 24s3.667-.015 4.947-.072c1.277-.06 2.148-.262 2.913-.558.788-.306 1.459-.718 2.126-1.384.666-.667 1.079-1.335 1.384-2.126.296-.765.499-1.636.558-2.913.06-1.28.072-1.687.072-4.947s-.015-3.667-.072-4.947c-.06-1.277-.262-2.149-.558-2.913-.306-.789-.718-1.459-1.384-2.126C21.319 1.347 20.651.935 19.86.63c-.765-.297-1.636-.499-2.913-.558C15.667.012 15.26 0 12 0m0 2.16c1.402 0 1.592.002 2.12.03 1.393.053 2.08.21 2.45.344a3.88 3.88 0 0 1 1.316.86c.364.363.627.783.86 1.316.134.37.291 1.057.344 2.45.028.528.03.718.03 2.12s-.002 1.592-.03 2.12c-.053 1.393-.21 2.08-.344 2.45a3.88 3.88 0 0 1-.86 1.316 3.88 3.88 0 0 1-1.316.86c-.37.134-1.057.291-2.45.344-.528.028-.718.03-2.12.03s-1.592-.002-2.12-.03c-1.393-.053-2.08-.21-2.45-.344a3.88 3.88 0 0 1-1.316-.86 3.88 3.88 0 0 1-.86-1.316c-.134-.37-.291-1.057-.344-2.45C2.162 13.592 2.16 13.402 2.16 12s.002-1.592.03-2.12c.053-1.393.21-2.08.344-2.45a3.88 3.88 0 0 1 .86-1.316A3.88 3.88 0 0 1 5.4 3.66c.37-.134 1.057-.291 2.45-.344C8.408 2.162 8.598 2.16 12 2.16" />
        <path d="M12 5.838a6.162 6.162 0 1 0 0 12.324 6.162 6.162 0 0 0 0-12.324M12 16a4 4 0 1 1 0-8 4 4 0 0 1 0 8m6.406-11.845a1.44 1.44 0 1 0 0 2.881 1.44 1.44 0 0 0 0-2.881" />
      </svg>
    ),
    facebook: (
      <svg viewBox="0 0 24 24" fill="currentColor" className="h-4 w-4">
        <path d="M24 12.073c0-6.627-5.373-12-12-12s-12 5.373-12 12c0 5.99 4.388 10.954 10.125 11.854v-8.385H7.078v-3.47h3.047V9.43c0-3.007 1.792-4.669 4.533-4.669 1.312 0 2.686.235 2.686.235v2.953H15.83c-1.491 0-1.956.925-1.956 1.874v2.25h3.328l-.532 3.47h-2.796v8.385C19.612 23.027 24 18.062 24 12.073" />
      </svg>
    ),
  };
  return <span className="inline-flex">{icons[name] ?? null}</span>;
}

export default function GlanceStrip() {
  const { t } = useI18n();
  const leadsAllowed = useFeatureEnabled("leads");
  const [platformMsgs, setPlatformMsgs] = useState<Record<string, number>>({});
  const [channels, setChannels] = useState<ChannelRow[]>([]);
  const [biz, setBiz] = useState<BizRow[]>([]);
  const [totalReviews, setTotalReviews] = useState<number | null>(null);
  const [avgRating, setAvgRating] = useState<number | null>(null);
  const [postStats, setPostStats] = useState<{ total: number; published: number; scheduled: number; draft: number } | null>(null);
  const [reviewPoints, setReviewPoints] = useState<TimeseriesPoint[]>([]);
  const [chartMetric, setChartMetric] = useState<ChartMetric>("rating");
  const [activeChart, setActiveChart] = useState<"reviews" | "share" | null>(null);
  const [leadStats, setLeadStats] = useState<{ total: number; new: number; followUp: number; converted: number } | null>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      // Messages per platform from inbox threads. A platform with no threads
      // and a platform that was never connected both render as 0 here, which
      // is why the card also reads /channels below and says which it is.
      try {
        const data = await apiFetch("/api/v1/inbox/threads?limit=500");
        const threads = (data?.threads ?? []) as { platform: string | null; message_count: number }[];
        const per: Record<string, number> = {};
        for (const t of threads) {
          const p = t.platform ?? "unknown";
          per[p] = (per[p] ?? 0) + (t.message_count ?? 0);
        }
        if (!cancelled) setPlatformMsgs(per);
      } catch {
        /* leave empty */
      }

      // Per-business reviews + rating via each Google channel's overview.
      try {
        const chans = await apiFetch("/api/v1/channels?limit=100");
        const list = (Array.isArray(chans) ? chans : (chans?.channels ?? [])) as {
          id: string; display_name: string | null; platform?: string | null; status?: string | null;
        }[];
        if (!cancelled) {
          setChannels(
            list.map((c) => ({
              id: c.id,
              platform: (c.platform ?? "").toString(),
              name: c.display_name ?? "",
              status: (c.status ?? "").toString(),
            })),
          );
        }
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
    // Leads are by stage from the board list. Both re-fetch while the tab is
    // visible so publishing/scheduling/replying updates the cards without a
    // full reload; hidden tabs are skipped to avoid background polling.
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

    const loadLeads = async () => {
      try {
        const { leads } = await fetchLeads({ limit: 200 });
        if (cancelled) return;
        const stats = { total: leads.length, new: 0, followUp: 0, converted: 0 };
        for (const l of leads) {
          if (l.stage === "new" || l.stage === "qualified") stats.new++;
          else if (l.stage === "follow_up") stats.followUp++;
          else if (l.stage === "converted") stats.converted++;
        }
        setLeadStats(stats);
      } catch {
        /* keep last known values */
      }
    };

    const tick = () => {
      if (typeof document !== "undefined" && document.visibilityState !== "visible") return;
      void loadStats();
      void loadLeads();
    };

    void tick();
    timer = setInterval(tick, 45_000);
    const onVisibility = () => {
      if (document.visibilityState === "visible") {
        void loadStats();
        void loadLeads();
      }
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      cancelled = true;
      if (timer) clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, []);

  const connectedMessaging = connectedMessagingPlatforms(channels);
  const visiblePlatforms = platformConfig.filter((p) =>
    connectedMessaging.includes(p.key),
  );
  const hasMessaging = visiblePlatforms.length > 0;
  const totalMsgs = visiblePlatforms.reduce(
    (sum, p) => sum + (platformMsgs[p.key] ?? 0),
    0,
  );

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
    <div className={`grid grid-cols-2 gap-px bg-ink/[0.06] dark:bg-fog/[0.06] ${hasMessaging ? "sm:grid-cols-3 xl:grid-cols-5" : "sm:grid-cols-3"}`}>
      {/* Messages card — hidden until a messaging channel is connected. */}
      {hasMessaging && (
      <div className="bg-white p-4 dark:bg-[#1d1636]">
        <div className="flex items-center justify-between">
          <p className="font-sans text-[9px] font-semibold uppercase tracking-[0.18em] text-ink/65 dark:text-fog/65">{t.dashboard.glance.messages}</p>
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" className="h-5 w-5 text-deep-violet/70 dark:text-violet-soft/70" aria-hidden>
            <path d="M21 15a2 2 0 0 1-2 2H8l-5 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
            <path d="M8 9h8M8 13h5" />
          </svg>
        </div>
        <p className="mt-1 font-display text-[44px] font-semibold leading-none tracking-[-0.04em] tabular-nums text-ink dark:text-fog sm:text-[52px]">{totalMsgs}</p>
        <div className="mt-3 space-y-2">
          {visiblePlatforms.map(({ key, label, bg, text, border }) => {
            const linked = channels.filter((c) => c.platform === key);
            const count = platformMsgs[key] ?? 0;
            return (
              <div key={key} className={`rounded-[8px] border ${linked.length ? `${border} ${bg}` : "border-ink/[0.06] dark:border-fog/[0.06]"} px-2.5 py-1.5`}>
                <div className="flex items-center gap-2">
                  <span className={linked.length ? text : "opacity-40"}><PlatformIcon name={key} /></span>
                  <span className="flex-1 text-[12px] font-medium text-ink/70 dark:text-fog/70">{label}</span>
                  <span className={`text-[12px] font-bold ${linked.length ? "text-ink dark:text-fog" : "text-ink/65 dark:text-fog/65"}`}>{count}</span>
                </div>
                {/* The real state, so a zero is never a guess. */}
                <p className="mt-0.5 pl-6 text-[11px] leading-snug text-ink/65 dark:text-fog/65">
                  {linked.length === 0
                    ? t.dashboard.glance.notConnected
                    : count === 0
                      ? `${t.dashboard.glance.connectedNoMessages} · ${linked.map((c) => c.name).filter(Boolean).join(", ")}`
                      : linked.map((c) => c.name).filter(Boolean).join(", ") || label}
                </p>
              </div>
            );
          })}
        </div>
      </div>
      )}

      {/* Leads card stays visible on plans without Leads as a locked card. */}
      {leadsAllowed === false && (
        <div className="bg-white p-4 dark:bg-[#1d1636]">
          <PlanRequiredCard feature="leads" compact />
        </div>
      )}
      {hasMessaging && leadsAllowed !== false && (
      <Link href="/dashboard/leads" aria-label="Open leads">
        <div className="h-full bg-white p-4 transition hover:bg-deep-violet/[0.03] dark:bg-[#1d1636] dark:hover:bg-violet-soft/[0.05]">
          <div className="flex items-center justify-between">
            <p className="font-sans text-[9px] font-semibold uppercase tracking-[0.18em] text-ink/65 dark:text-fog/65">{t.dashboard.glance.leads}</p>
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" className="h-5 w-5 text-deep-violet/70 dark:text-violet-soft/70" aria-hidden>
              <path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2" />
              <circle cx="9" cy="7" r="4" />
              <path d="M19 8v6M16 11h6" />
            </svg>
          </div>
          <p className="mt-1 font-display text-[44px] font-semibold leading-none tracking-[-0.04em] tabular-nums text-ink dark:text-fog sm:text-[52px]">{leadStats ? leadStats.total : "-"}</p>
          {leadStats ? (
            <div className="mt-3 space-y-1.5">
              <div className="flex items-center justify-between text-[12px]">
                <span className="text-ink/65 dark:text-fog/65">{t.dashboard.glance.new}</span>
                <span className="font-bold text-ink dark:text-fog">{leadStats.new}</span>
              </div>
              <div className="flex items-center justify-between text-[12px]">
                <span className="text-ink/65 dark:text-fog/65">{t.dashboard.glance.inFollowUp}</span>
                <span className="font-bold text-deep-violet dark:text-violet-soft">{leadStats.followUp}</span>
              </div>
              <div className="flex items-center justify-between text-[12px]">
                <span className="text-ink/65 dark:text-fog/65">{t.dashboard.glance.converted}</span>
                <span className="font-bold text-ink dark:text-fog">{leadStats.converted}</span>
              </div>
            </div>
          ) : (
            <p className="mt-2 text-[11px] text-ink/65 dark:text-fog/65">{t.dashboard.glance.allChannels}</p>
          )}
          {leadStats && leadStats.total === 0 ? (
            <p className="mt-2 text-[11px] leading-snug text-ink/65 dark:text-fog/65">
              {t.dashboard.glance.capturedFromMessages}
            </p>
          ) : null}
        </div>
      </Link>
      )}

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
      {/* Fillers keep the hairline ledger complete: 5 cells wrap 2+2+1 on
          phones and 3+2 on tablets, which would leave a grey hole. */}
      {hasMessaging ? (
        <>
          <div aria-hidden className="block bg-white sm:hidden dark:bg-[#1d1636]" />
          <div aria-hidden className="hidden bg-white sm:block xl:hidden dark:bg-[#1d1636]" />
        </>
      ) : (
        <div aria-hidden className="block bg-white sm:hidden dark:bg-[#1d1636]" />
      )}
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
