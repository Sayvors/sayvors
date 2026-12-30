"use client";

import Link from "next/link";
import { Suspense, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";

import LogoLoader from "@/components/LogoLoader";
import SectionTabs from "@/components/dashboard/SectionTabs";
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
import { useI18n } from "@/lib/i18n/I18nProvider";
import { hasGrantedPilotFeature } from "@/lib/pilot-pricing";
import {
  resolveTab,
  sectionByKey,
  sectionHref,
  visibleTabsFor,
} from "@/lib/dashboard-ia";

const SECTION = sectionByKey("growth");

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
  const { t } = useI18n();
  const searchParams = useSearchParams();
  const access = useSectionAccess(SECTION);
  const reportsAccess = useSectionAccess(sectionByKey("reports"));
  // Q2: employee_mentions is live even when Reports (pilot) is not granted.
  const employeeMentionsHome =
    !reportsAccess.packageAllowed && access.features?.employee_mentions === true;
  const visibleDefs = visibleTabsFor(SECTION, access.features);
  const defaultTab = visibleDefs[0]?.key ?? "performance";
  const tab = resolveTab(SECTION.tabs, searchParams.get("tab"), defaultTab);
  const tabDef = SECTION.tabs.find((def) => def.key === tab);
  const tabBlocked =
    !access.packageAllowed || !tabDef || !access.tabAllowed(tabDef.features);
  const view = searchParams.get("view") || "";
  const tabs = visibleDefs.map((def) => ({
    key: def.key,
    label: t.ia.tabs[def.key],
    href: sectionHref(SECTION.href, def.key),
    active: tab === def.key,
    pilot: hasGrantedPilotFeature(def.pilotKeys, access.features),
  }));

  if (!access.roleAllowed) return <SectionForbidden />;

  return (
    <div className="team-ui flex h-full min-h-0 flex-col overflow-hidden bg-[var(--ui-page)]">
      <div className="shrink-0 px-4 pb-3 pt-3 sm:px-6 sm:pb-4 sm:pt-6">
        <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-1">
          <div className="min-w-0">
            <h1 className="text-[18px] font-bold tracking-tight text-[var(--ui-text)] sm:text-[22px]">
              {t.ia.sections.growth}
            </h1>
            <p className="mt-0.5 hidden max-w-2xl text-[12px] leading-relaxed text-[var(--ui-ink-2)] sm:block sm:text-[13px]">
              {t.ia.subtitles?.growth ?? ""}
            </p>
          </div>
          {tabs.length > 0 && (
            <div className="min-w-0 flex-1 sm:flex-none">
              <SectionTabs
                tabs={tabs}
                ariaLabel={t.ia.sections.growth}
                className="mb-0"
              />
            </div>
          )}
        </div>
      </div>
      <div className="min-h-0 flex-1 overflow-hidden">
        {tabBlocked && (
          <div className="h-full overflow-y-auto p-6">
            <SectionUpgradeCard
              sectionLabel={access.packageAllowed ? t.ia.tabs[tab] : t.ia.sections.growth}
            />
          </div>
        )}
        {!tabBlocked && tab === "performance" && view === "employee-mentions" && employeeMentionsHome && (
          <div className="h-full overflow-y-auto p-4 sm:p-6">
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
          </div>
        )}
        {!tabBlocked && tab === "performance" && !(view === "employee-mentions" && employeeMentionsHome) && (
          <PerformancePanel
            view={view}
            employeeMentionsHref={employeeMentionsHome ? "/dashboard/growth?tab=performance&view=employee-mentions" : undefined}
          />
        )}
        {!tabBlocked && tab === "reviewRequests" && (
          <div className="team-ui h-full min-h-0 overflow-y-auto p-4 sm:p-6">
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
        )}
        {!tabBlocked && tab === "visibility" && (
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
        )}
        {!tabBlocked && tab === "content" && (
          <div className="h-full min-h-0 overflow-hidden">
            <PostsMediaPage />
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
