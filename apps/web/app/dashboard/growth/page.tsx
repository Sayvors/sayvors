"use client";

import Link from "next/link";
import { Suspense, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";

import LogoLoader from "@/components/LogoLoader";
import SectionOverviewCard, {
  SectionBackButton,
  formatCardFigure,
  type SectionCardBadge,
  type SectionOverviewCardData,
} from "@/components/dashboard/SectionOverviewCard";
import SectionUpgradeCard from "@/components/dashboard/SectionUpgradeCard";
import { SectionForbidden, useSectionAccess } from "@/components/dashboard/SectionGate";
import PlanGate from "@/components/billing/PlanGate";
import OverviewPanel from "@/components/analytics/OverviewPanel";
import InsightsPanel from "@/components/analytics/InsightsPanel";
import GrowthPanel from "@/components/analytics/GrowthPanel";
import CampaignsSection from "@/components/analytics/CampaignsSection";
import ReviewRequestLog from "@/components/dashboard/ReviewRequestLog";
import AskForReview from "@/components/dashboard/AskForReview";
import BulkReviewRequests from "@/components/dashboard/BulkReviewRequests";
import QRCodeGenerator from "@/components/dashboard/QRCodeGenerator";
import BenchmarkPage from "@/app/dashboard/benchmark/page";
import BenchmarkComparePage from "@/app/dashboard/benchmark/compare/page";
import LocalRankPage from "@/app/dashboard/local-rank/page";
import PostsMediaPage from "@/app/dashboard/posts-media/page";
import FoodicsAnalytics from "@/components/integrations/FoodicsAnalytics";
import StaffPanel from "@/components/analytics/StaffPanel";
import StaffProfile from "@/components/analytics/StaffProfile";
import { apiFetch } from "@/lib/api-rag";
import { isSavedPlaceBenchmarkReady, type SavedPlace } from "@/lib/api-benchmark";
import { useI18n } from "@/lib/i18n/I18nProvider";
import { hasGrantedPilotFeature } from "@/lib/pilot-pricing";
import {
  sectionByKey,
  sectionHref,
  visibleTabsFor,
  type DashboardTabKey,
} from "@/lib/dashboard-ia";

const SECTION = sectionByKey("growth");
const PERFORMANCE_WINDOW_DAYS = 30;

/** Resolve a URL tab to a known Growth tab, or "" for the card overview. */
function resolvedUrlTab(raw: string | null): DashboardTabKey | "" {
  if (!raw) return "";
  const value = raw.trim();
  const match = SECTION.tabs.find(
    (def) => def.key === value || (def.aliases || []).some((alias) => alias === value),
  );
  return match ? match.key : "";
}

interface GrowthFacts {
  performance: {
    avgRating: number | null;
    ratingDelta: number | null;
    newReviews: number | null;
    responseRate: number | null;
    awaitingReply: number | null;
  } | null;
  reviewRequests: {
    sent: number | null;
    reviewsViaRequest: number | null;
    conversionRate: number | null;
    failed: number | null;
  } | null;
  activeCampaigns: number | null;
  visibility: {
    competitors: number;
    ready: number;
    inHeatmap: number;
    reviewsCached: number;
    failed: number;
  } | null;
  content: {
    total: number | null;
    published: number | null;
    scheduled: number | null;
    draft: number | null;
  } | null;
}

const EMPTY_FACTS: GrowthFacts = {
  performance: null,
  reviewRequests: null,
  activeCampaigns: null,
  visibility: null,
  content: null,
};

function asObject(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" ? (value as Record<string, unknown>) : {};
}

function asCount(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

/**
 * Every card reads the same bounded endpoints its own page renders, so the
 * overview never invents figures or quotes stale/unused APIs. AllSettled keeps
 * one unavailable endpoint from blanking the others; null never renders as 0.
 */
function useGrowthFacts(
  wantReviewRequests: boolean,
  wantVisibility: boolean,
  wantContent: boolean,
) {
  const [facts, setFacts] = useState<GrowthFacts>(EMPTY_FACTS);

  useEffect(() => {
    let active = true;
    const load = async () => {
      const results = await Promise.allSettled([
        apiFetch(`/api/v1/analytics/pulse?days=${PERFORMANCE_WINDOW_DAYS}`),
        wantReviewRequests
          ? apiFetch(`/api/v1/analytics/growth-cards?days=${PERFORMANCE_WINDOW_DAYS}`)
          : Promise.resolve(null),
        wantReviewRequests
          ? apiFetch("/api/v1/analytics/campaigns")
          : Promise.resolve(null),
        wantVisibility ? apiFetch("/api/v1/benchmark/places") : Promise.resolve(null),
        wantContent ? apiFetch("/api/v1/posts/stats") : Promise.resolve(null),
      ]);
      if (!active) return;
      const [pulseRes, growthCardsRes, campaignsRes, placesRes, postsRes] = results;

      const reputation = asObject(asObject(pulseRes.status === "fulfilled" ? pulseRes.value : null).reputation);
      const performance =
        pulseRes.status === "fulfilled" && asCount(reputation.avg_rating) !== null
          ? {
              avgRating: asCount(reputation.avg_rating),
              ratingDelta: asCount(reputation.rating_delta),
              newReviews: asCount(reputation.new_reviews),
              responseRate: asCount(reputation.response_rate),
              awaitingReply: asCount(reputation.awaiting_reply),
            }
          : null;

      const funnel = asObject(asObject(growthCardsRes.status === "fulfilled" ? growthCardsRes.value : null).funnel);
      const sent = asCount(funnel.requests_sent);
      const reviewRequests =
        growthCardsRes.status === "fulfilled" && sent !== null
          ? {
              sent,
              reviewsViaRequest: asCount(funnel.reviews_via_request),
              conversionRate: asCount(funnel.conversion_rate),
              failed: asCount(funnel.failed),
            }
          : null;

      const activeCampaigns =
        campaignsRes.status === "fulfilled" && Array.isArray(campaignsRes.value)
          ? (campaignsRes.value as unknown[]).filter((row) => {
              const status = asObject(row).status;
              return status === "active" || status === "scheduled";
            }).length
          : null;

      const savedPlaces =
        placesRes.status === "fulfilled" && Array.isArray(placesRes.value)
          ? (placesRes.value as unknown[]).map(asObject)
          : null;
      const visibility =
        savedPlaces !== null
          ? {
              competitors: savedPlaces.length,
              ready: savedPlaces.filter((place) =>
                isSavedPlaceBenchmarkReady(place as unknown as SavedPlace),
              ).length,
              inHeatmap: savedPlaces.filter((place) => place.in_heatmap === true).length,
              reviewsCached: savedPlaces.reduce(
                (sum, place) => sum + (asCount(place.reviews_cached) ?? 0),
                0,
              ),
              failed: savedPlaces.filter((place) => Boolean(place.last_scrape_error)).length,
            }
          : null;

      const postStats = asObject(postsRes.status === "fulfilled" ? postsRes.value : null);
      const content =
        postsRes.status === "fulfilled" && asCount(postStats.total) !== null
          ? {
              total: asCount(postStats.total),
              published: asCount(postStats.published),
              scheduled: asCount(postStats.scheduled),
              draft: asCount(postStats.draft),
            }
          : null;

      setFacts({ performance, reviewRequests, activeCampaigns, visibility, content });
    };
    void load();
    return () => {
      active = false;
    };
    // Re-run only when the visible card set changes.
  }, [wantReviewRequests, wantVisibility, wantContent]);

  return facts;
}

function PerformancePanel({
  view,
  employeeMentionsHref,
}: {
  view: string;
  employeeMentionsHref?: string;
}) {
  const { t } = useI18n();
  const [foodicsConnected, setFoodicsConnected] = useState(false);
  const [tab, setTab] = useState<"overview" | "growth" | "foodics">(
    view === "growth" ? "growth" : view === "foodics" ? "foodics" : "overview",
  );

  // Foodics analytics is only offered when a live Foodics connection exists;
  // a missing/demo/needs-reauth token must not surface an empty Foodics tab.
  useEffect(() => {
    let cancelled = false;
    apiFetch("/api/v1/integrations/foodics/analytics?days=1")
      .then((out) => {
        if (cancelled) return;
        setFoodicsConnected(Boolean((out as { connected?: boolean } | null)?.connected));
      })
      .catch(() => {
        if (!cancelled) setFoodicsConnected(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const effectiveTab: "overview" | "growth" | "foodics" =
    tab === "foodics" && !foodicsConnected ? "overview" : tab;

  const tabButton = (key: "overview" | "growth" | "foodics", label: string) => (
    <button
      type="button"
      onClick={() => setTab(key)}
      aria-pressed={effectiveTab === key}
      className={`inline-flex min-h-8 items-center rounded-[6px] px-3 py-1 text-[11.5px] font-semibold outline-none transition focus-visible:ring-2 focus-visible:ring-deep-violet/40 ${
        effectiveTab === key
          ? "bg-white text-deep-violet shadow-sm dark:bg-ink dark:text-fog"
          : "text-ink/65 hover:bg-white/60 hover:text-ink/80 dark:text-fog/65 dark:hover:bg-ink/40"
      }`}
    >
      {label}
    </button>
  );

  // One toolbar row shared by every view: sub-tabs on the left, the panel's
  // own location/range controls on the right (passed as `leading`).
  const subtabs = (
    <div
      aria-label={t.ia.tabs.performance}
      className="flex flex-wrap items-center gap-1 rounded-[8px] bg-ink/[0.04] p-1 dark:bg-fog/[0.06]"
    >
      {tabButton("overview", t.ia.backToOverview)}
      {tabButton("growth", t.ia.growthInsightsLink)}
      {foodicsConnected && tabButton("foodics", t.ia.foodicsOverview)}
      {employeeMentionsHref && (
        <Link
          href={employeeMentionsHref}
          className="inline-flex min-h-8 items-center rounded-[6px] px-3 py-1 text-[11.5px] font-semibold text-deep-violet transition hover:bg-white/60"
        >
          {t.ia.reportSections.employeeMentions}
        </Link>
      )}
    </div>
  );

  return (
    <div className="team-ui flex h-full min-h-0 flex-col overflow-hidden">
      <div className="min-h-0 flex-1 overflow-hidden">
        {effectiveTab === "growth" ? (
          <PlanGate surface="/dashboard/growth">
            <GrowthPanel leading={subtabs} />
          </PlanGate>
        ) : effectiveTab === "foodics" ? (
          <div className="h-full overflow-y-auto px-4 pb-6 pt-4 sm:px-6">
            <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
              {subtabs}
            </div>
            <FoodicsAnalytics />
          </div>
        ) : (
          <>
            <OverviewPanel leading={subtabs} />
            <section
              id="interpretation"
              aria-label={t.ia.interpretationTitle}
              className="border-t border-[var(--ui-line)] px-4 pb-6 pt-5 sm:px-6"
            >
              <div className="mx-auto w-full max-w-[1320px]">
                <h2 className="text-[16px] font-bold text-[var(--ui-text)]">
                  {t.ia.interpretationTitle}
                </h2>
                <p className="mt-0.5 text-[12px] text-[var(--ui-ink-2)]">
                  {t.ia.interpretationSubtitle}
                </p>
              </div>
              <InsightsPanel embedded />
            </section>
          </>
        )}
      </div>
    </div>
  );
}

function GrowthInner() {
  const { t, locale } = useI18n();
  const searchParams = useSearchParams();
  const access = useSectionAccess(SECTION);
  const reportsAccess = useSectionAccess(sectionByKey("reports"));
  // Q2: employee_mentions is live even when Reports (pilot) is not granted.
  const employeeMentionsHome =
    !reportsAccess.packageAllowed && access.features?.employee_mentions === true;
  const visibleDefs = visibleTabsFor(SECTION, access.features);
  const rawTab = searchParams.get("tab");
  const urlTab = resolvedUrlTab(rawTab);
  // A card click overrides the URL immediately; a new deep link clears it.
  const [override, setOverride] = useState<DashboardTabKey | "" | null>(null);
  useEffect(() => {
    setOverride(null);
  }, [rawTab]);
  const tab: DashboardTabKey | null =
    override !== null ? override || null : urlTab || null;
  const tabDef = SECTION.tabs.find((def) => def.key === tab);
  const tabBlocked =
    tab !== null &&
    (!access.packageAllowed || !tabDef || !access.tabAllowed(tabDef.features));
  const view = searchParams.get("view") || "";
  const visibleKeys = visibleDefs.map((def) => def.key);
  const facts = useGrowthFacts(
    visibleKeys.includes("reviewRequests"),
    visibleKeys.includes("visibility"),
    visibleKeys.includes("content"),
  );

  const openCard = (key: DashboardTabKey) => {
    setOverride(key);
    if (typeof window !== "undefined") {
      window.history.pushState({}, "", sectionHref(SECTION.href, key));
    }
  };
  const goBack = () => {
    setOverride("");
    if (typeof window !== "undefined") {
      window.history.pushState({}, "", SECTION.href);
    }
  };

  if (!access.roleAllowed) return <SectionForbidden />;

  const c = t.ia.growthCards;
  const responseRate =
    facts.performance?.responseRate !== null && facts.performance?.responseRate !== undefined
      ? `${formatCardFigure(facts.performance.responseRate, locale)}%`
      : null;
  const ratingDelta = facts.performance?.ratingDelta ?? 0;
  const failedRequests = facts.reviewRequests?.failed ?? 0;
  const failedSyncs = facts.visibility?.failed ?? 0;
  const conversionRate =
    facts.reviewRequests?.conversionRate !== null && facts.reviewRequests?.conversionRate !== undefined
      ? `${formatCardFigure(facts.reviewRequests.conversionRate, locale)}%`
      : null;

  const cardsByKey: Partial<Record<DashboardTabKey, SectionOverviewCardData>> = {
    performance: {
      key: "performance",
      title: t.ia.tabs.performance,
      description: c.descriptions.performance,
      stats: [
        {
          label: c.avgRating,
          value:
            facts.performance?.avgRating !== null && facts.performance?.avgRating !== undefined
              ? `${formatCardFigure(facts.performance.avgRating, locale)} ★`
              : null,
        },
        { label: c.newReviews, value: facts.performance?.newReviews ?? null },
        { label: c.responseRate, value: responseRate },
        { label: c.awaitingReply, value: facts.performance?.awaitingReply ?? null },
      ],
    },
    reviewRequests: {
      key: "reviewRequests",
      title: t.ia.tabs.reviewRequests,
      description: c.descriptions.reviewRequests,
      stats: [
        { label: c.requestsSent, value: facts.reviewRequests?.sent ?? null },
        { label: c.reviewsViaRequests, value: facts.reviewRequests?.reviewsViaRequest ?? null },
        { label: c.conversion, value: conversionRate },
        { label: c.activeCampaigns, value: facts.activeCampaigns },
      ],
    },
    visibility: {
      key: "visibility",
      title: t.ia.tabs.visibility,
      description: c.descriptions.visibility,
      stats: [
        { label: c.competitorsTracked, value: facts.visibility?.competitors ?? null },
        { label: c.readyToCompare, value: facts.visibility?.ready ?? null },
        { label: c.inHeatmap, value: facts.visibility?.inHeatmap ?? null },
        { label: c.peerReviews, value: facts.visibility?.reviewsCached ?? null },
      ],
    },
    content: {
      key: "content",
      title: t.ia.tabs.content,
      description: c.descriptions.content,
      stats: [
        { label: c.published, value: facts.content?.published ?? null },
        { label: c.scheduled, value: facts.content?.scheduled ?? null },
        { label: c.drafts, value: facts.content?.draft ?? null },
        { label: c.totalPosts, value: facts.content?.total ?? null },
      ],
    },
  };

  const cardBadgesByKey: Partial<Record<DashboardTabKey, SectionCardBadge[]>> = {
    performance:
      ratingDelta !== 0
        ? [
            {
              text: (ratingDelta > 0 ? c.ratingUp : c.ratingDown).replace(
                "{delta}",
                `${ratingDelta > 0 ? "+" : ""}${formatCardFigure(ratingDelta, locale)}`,
              ),
              tone: ratingDelta > 0 ? "ok" : "warn",
            },
          ]
        : undefined,
    reviewRequests:
      failedRequests > 0
        ? [
            {
              text: c.failedBadge.replace("{n}", formatCardFigure(failedRequests, locale)),
              tone: "warn",
            },
          ]
        : undefined,
    visibility:
      failedSyncs > 0
        ? [
            {
              text: c.syncFailedBadge.replace("{n}", formatCardFigure(failedSyncs, locale)),
              tone: "warn",
            },
          ]
        : facts.visibility?.competitors === 0
          ? [{ text: c.addPeers, tone: "warn" }]
          : undefined,
  };

  return (
    <div className="team-ui flex h-full min-h-0 flex-col overflow-hidden bg-[var(--ui-page)]">
      <div className="shrink-0 px-4 pb-3 pt-3 sm:px-6 sm:pb-4 sm:pt-6">
        <h1 className="text-[18px] font-bold tracking-tight text-[var(--ui-text)] sm:text-[22px]">
          {t.ia.sections.growth}
        </h1>
        <p className="mt-0.5 hidden max-w-2xl text-[12px] leading-relaxed text-[var(--ui-ink-2)] sm:block sm:text-[13px]">
          {t.ia.subtitles?.growth ?? ""}
        </p>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto px-4 pb-6 sm:px-6">
        {!tab ? (
          <div
            aria-label={t.ia.sections.growth}
            className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4"
          >
            {visibleDefs.map((def) => {
              const card = cardsByKey[def.key];
              return card ? (
                <SectionOverviewCard
                  key={def.key}
                  data={card}
                  href={sectionHref(SECTION.href, def.key)}
                  onOpen={() => openCard(def.key)}
                  locale={locale}
                  openLabel={c.open.replace("{name}", card.title)}
                  badges={[
                    ...(cardBadgesByKey[def.key] ?? []),
                    ...(hasGrantedPilotFeature(def.pilotKeys, access.features)
                      ? [{ text: t.ia.pilotLabel, tone: "pilot" as const }]
                      : []),
                  ]}
                />
              ) : null;
            })}
          </div>
        ) : (
          <div className="h-full min-h-0">
            <SectionBackButton label={c.back} onClick={goBack} />
            {tabBlocked ? (
              <SectionUpgradeCard
                sectionLabel={access.packageAllowed ? t.ia.tabs[tab] : t.ia.sections.growth}
              />
            ) : tab === "performance" && view === "employee-mentions" && employeeMentionsHome ? (
              <div className="mx-auto w-full max-w-[1320px] space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h2 className="text-[16px] font-bold text-[var(--ui-text)]">
                    {t.ia.reportSections.employeeMentions}
                  </h2>
                  <Link
                    href="/dashboard/growth?tab=performance"
                    className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3 py-1.5 text-[11.5px] font-semibold text-[var(--ui-text)]"
                  >
                    {t.ia.backToOverview}
                  </Link>
                </div>
                {searchParams.get("staff") ? (
                  <StaffProfile staffId={searchParams.get("staff") || ""} />
                ) : (
                  <StaffPanel />
                )}
              </div>
            ) : tab === "performance" ? (
              <PerformancePanel
                view={view}
                employeeMentionsHref={employeeMentionsHome ? "/dashboard/growth?tab=performance&view=employee-mentions" : undefined}
              />
            ) : tab === "reviewRequests" ? (
              <div className="team-ui h-full min-h-0 overflow-y-auto">
                <div className="grid w-full gap-4">
                  <CampaignsSection />
                  <BulkReviewRequests channelId={null} />
                  <div className="grid gap-4 lg:grid-cols-2">
                    <AskForReview />
                    <QRCodeGenerator />
                  </div>
                  <ReviewRequestLog />
                </div>
              </div>
            ) : tab === "visibility" ? (
              <div className="team-ui h-full min-h-0 overflow-hidden">
                <PlanGate surface="/dashboard/benchmark">
                  {view === "compare" ? (
                    <BenchmarkComparePage />
                  ) : view === "rank-grid" ? (
                    <LocalRankPage />
                  ) : (
                    <BenchmarkPage />
                  )}
                </PlanGate>
              </div>
            ) : (
              <div className="h-full min-h-0 overflow-hidden">
                <PostsMediaPage />
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

export default function GrowthPage() {
  return (
    <Suspense
      fallback={
        <div className="flex h-full items-center justify-center">
          <LogoLoader size={32} />
        </div>
      }
    >
      <GrowthInner />
    </Suspense>
  );
}
