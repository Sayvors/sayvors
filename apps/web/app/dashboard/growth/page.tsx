"use client";

import Link from "next/link";
import { Suspense, useState } from "react";
import { useSearchParams } from "next/navigation";

import LogoLoader from "@/components/LogoLoader";
import SectionTabs from "@/components/dashboard/SectionTabs";
import SectionUpgradeCard from "@/components/dashboard/SectionUpgradeCard";
import { SectionForbidden, useSectionAccess } from "@/components/dashboard/SectionGate";
import PlanGate from "@/components/billing/PlanGate";
import OverviewPanel from "@/components/analytics/OverviewPanel";
import InsightsPanel from "@/components/analytics/InsightsPanel";
import GrowthPanel from "@/components/analytics/GrowthPanel";
import BenchmarkPage from "@/app/dashboard/benchmark/page";
import BenchmarkComparePage from "@/app/dashboard/benchmark/compare/page";
import LocalRankPage from "@/app/dashboard/local-rank/page";
import PostsMediaPage from "@/app/dashboard/posts-media/page";
import FoodicsAnalytics from "@/components/integrations/FoodicsAnalytics";
import { useI18n } from "@/lib/i18n/I18nProvider";
import {
  resolveTab,
  sectionByKey,
  sectionHref,
  visibleTabsFor,
} from "@/lib/dashboard-ia";

const SECTION = sectionByKey("growth");

function PerformancePanel({ view }: { view: string }) {
  const { t } = useI18n();
  const [tab, setTab] = useState<"overview" | "growth" | "foodics">(
    view === "growth" ? "growth" : view === "foodics" ? "foodics" : "overview",
  );

  const tabButton = (key: "overview" | "growth" | "foodics", label: string) => (
    <button
      type="button"
      onClick={() => setTab(key)}
      aria-pressed={tab === key}
      className={`rounded-full px-3 py-1 text-[11.5px] font-semibold transition ${
        tab === key
          ? "bg-deep-violet text-white"
          : "bg-ink/[0.04] text-ink/65 hover:bg-ink/[0.08]"
      }`}
    >
      {label}
    </button>
  );

  return (
    <div className="team-ui h-full min-h-0 overflow-y-auto">
      <div className="flex shrink-0 flex-wrap items-center gap-2 px-4 pt-4 sm:px-6">
        {tabButton("overview", t.ia.backToOverview)}
        {tabButton("growth", t.ia.growthInsightsLink)}
        {tabButton("foodics", t.ia.foodicsOverview)}
      </div>
      <div className="min-h-0">
        {tab === "growth" ? (
          <PlanGate surface="/dashboard/growth">
            <GrowthPanel />
          </PlanGate>
        ) : tab === "foodics" ? (
          <div className="px-4 pb-6 pt-4 sm:px-6">
            <FoodicsAnalytics />
          </div>
        ) : (
          <>
            <OverviewPanel />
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
  }));

  if (!access.roleAllowed) return <SectionForbidden />;

  return (
    <div className="team-ui flex h-full min-h-0 flex-col overflow-hidden bg-[var(--ui-page)]">
      <div className="shrink-0 px-4 pt-4 sm:px-6 sm:pt-6">
        <h1 className="text-[20px] font-bold tracking-tight text-[var(--ui-text)] sm:text-[22px]">
          {t.ia.sections.growth}
        </h1>
        <p className="mt-0.5 max-w-2xl text-[12px] leading-relaxed text-[var(--ui-ink-2)] sm:text-[13px]">
          {t.ia.subtitles?.growth ?? ""}
        </p>
        {tabs.length > 0 && (
          <div className="mt-4">
            <SectionTabs tabs={tabs} ariaLabel={t.ia.sections.growth} />
          </div>
        )}
      </div>
      <div className="min-h-0 flex-1 overflow-hidden">
        {tabBlocked && (
          <div className="h-full overflow-y-auto p-6">
            <SectionUpgradeCard
              sectionLabel={access.packageAllowed ? t.ia.tabs[tab] : t.ia.sections.growth}
            />
          </div>
        )}
        {!tabBlocked && tab === "performance" && <PerformancePanel view={view} />}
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
