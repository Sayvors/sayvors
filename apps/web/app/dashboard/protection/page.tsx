"use client";

import { Suspense, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import LogoLoader from "@/components/LogoLoader";
import SectionTabs from "@/components/dashboard/SectionTabs";
import SectionUpgradeCard from "@/components/dashboard/SectionUpgradeCard";
import { SectionForbidden, useSectionAccess } from "@/components/dashboard/SectionGate";
import GuardAlertsCases from "@/components/dashboard/GuardAlertsCases";
import GuardPage from "@/app/dashboard/guard/page";
import GuardLocationPage from "@/app/dashboard/guard/locations/[locationId]/page";
import GuardScanDetailPage from "@/app/dashboard/guard/scans/[scanId]/page";
import GuardReportGuidePage from "@/app/dashboard/guard/alerts/[alertId]/report-guide/page";
import GuardAlertDetailPage from "@/app/dashboard/guard/alerts/[alertId]/page";
import { apiFetch } from "@/lib/api-rag";
import { GUARD_ALERTS_CHANGED_EVENT } from "@/lib/guard-alerts-events";
import { useI18n } from "@/lib/i18n/I18nProvider";
import {
  resolveTab,
  sectionByKey,
  sectionHref,
  visibleTabsFor,
} from "@/lib/dashboard-ia";

const SECTION = sectionByKey("protection");

function ProtectionInner() {
  const { t } = useI18n();
  const searchParams = useSearchParams();
  const access = useSectionAccess(SECTION);
  const visibleDefs = visibleTabsFor(SECTION, access.features);
  const defaultTab = visibleDefs[0]?.key ?? "alertsCases";
  const tab = resolveTab(SECTION.tabs, searchParams.get("tab"), defaultTab);
  const tabDef = SECTION.tabs.find((def) => def.key === tab);
  const tabBlocked =
    !access.packageAllowed || !tabDef || !access.tabAllowed(tabDef.features);
  const branch = searchParams.get("branch") || "";
  const scan = searchParams.get("scan") || "";
  const alert = searchParams.get("alert") || "";
  const view = searchParams.get("view") || "";

  // Red dot on Alerts & cases while at least one alert is still OPEN.
  const [hasOpenAlerts, setHasOpenAlerts] = useState(false);
  useEffect(() => {
    let active = true;
    const load = async () => {
      try {
        const data = (await apiFetch("/api/v1/guard/alerts?status=OPEN&limit=1")) as {
          total?: number;
          items?: unknown[];
        };
        if (!active) return;
        const total = Number(
          data?.total ?? (Array.isArray(data?.items) ? data.items.length : 0),
        );
        setHasOpenAlerts(total > 0);
      } catch {
        if (active) setHasOpenAlerts(false);
      }
    };
    void load();
    const onChange = () => void load();
    window.addEventListener(GUARD_ALERTS_CHANGED_EVENT, onChange);
    return () => {
      active = false;
      window.removeEventListener(GUARD_ALERTS_CHANGED_EVENT, onChange);
    };
  }, [tab]);

  const tabs = visibleDefs.map((def) => ({
    key: def.key,
    label: t.ia.tabs[def.key],
    href: sectionHref(SECTION.href, def.key),
    active: tab === def.key,
    dot: def.key === "alertsCases" && hasOpenAlerts,
    dotLabel: t.ia.openAlerts,
  }));

  if (!access.roleAllowed) return <SectionForbidden />;

  return (
    <div className="team-ui flex h-full min-h-0 flex-col overflow-hidden bg-[var(--ui-page)]">
      <div className="shrink-0 px-4 pb-3 pt-3 sm:px-6 sm:pb-4 sm:pt-6">
        <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-1">
          <div className="min-w-0">
            <h1 className="text-[18px] font-bold tracking-tight text-[var(--ui-text)] sm:text-[22px]">
              {t.ia.sections.protection}
            </h1>
            <p className="mt-0.5 hidden max-w-2xl text-[12px] leading-relaxed text-[var(--ui-ink-2)] sm:block sm:text-[13px]">
              {t.ia.subtitles?.protection ?? ""}
            </p>
          </div>
          {tabs.length > 0 && (
            <div className="min-w-0 flex-1 sm:flex-none">
              <SectionTabs
                tabs={tabs}
                ariaLabel={t.ia.sections.protection}
                className="mb-0"
              />
            </div>
          )}
        </div>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto">
        {tabBlocked ? (
          <div className="p-6">
            <SectionUpgradeCard
              sectionLabel={
                access.packageAllowed
                  ? t.ia.tabs[tab]
                  : t.ia.sections.protection
              }
            />
          </div>
        ) : tab === "alertsCases" && alert && view === "report-guide" ? (
          <GuardReportGuidePage
            alertId={alert}
            backHref="/dashboard/protection?tab=alertsCases"
          />
        ) : tab === "alertsCases" && alert ? (
          <GuardAlertDetailPage alertId={alert} />
        ) : tab === "alertsCases" ? (
          <GuardAlertsCases />
        ) : tab === "branchChanges" && branch ? (
          <GuardLocationPage
            channelId={branch}
            backHref="/dashboard/protection?tab=branchChanges"
          />
        ) : tab === "scanningMonitoring" && scan ? (
          <GuardScanDetailPage scanId={scan} />
        ) : tab === "info" ? (
          <GuardPage key="protection-info" embedded docsOnly initialTab="monitoring" />
        ) : tab === "scanningMonitoring" ? (
          <GuardPage
            key="protection-scanning"
            embedded
            initialTab="brand"
            brandShowAlerts={false}
            brandShowGuide={false}
          />
        ) : (
          <GuardPage
            key="protection-changes"
            embedded
            initialTab="monitoring"
            initialChannel={branch}
            changesOnly
          />
        )}
      </div>
    </div>
  );
}

export default function ProtectionPage() {
  return (
    <Suspense
      fallback={
        <div className="flex h-full items-center justify-center">
          <LogoLoader size={32} />
        </div>
      }
    >
      <ProtectionInner />
    </Suspense>
  );
}
