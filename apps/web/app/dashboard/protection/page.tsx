"use client";

import { Suspense, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import LogoLoader from "@/components/LogoLoader";
import SectionOverviewCard, {
  SectionBackButton,
  formatCardFigure,
  type SectionOverviewCardData,
} from "@/components/dashboard/SectionOverviewCard";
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
  sectionByKey,
  sectionHref,
  visibleTabsFor,
  type DashboardTabKey,
} from "@/lib/dashboard-ia";

const SECTION = sectionByKey("protection");

/** Resolve a URL tab to a known Protection tab, or "" for the card overview. */
function resolvedUrlTab(raw: string | null): DashboardTabKey | "" {
  if (!raw) return "";
  const value = raw.trim();
  const match = SECTION.tabs.find(
    (def) => def.key === value || (def.aliases || []).some((alias) => alias === value),
  );
  return match ? match.key : "";
}
const CHANGES_WINDOW_DAYS = 30;

interface ProtectionFacts {
  locations: { total: number; monitored: number; enabled: boolean } | null;
  changes: { total: number } | null;
  alertsOpen: number | null;
  alertsTotal: number | null;
  brand: {
    scans: number;
    keywords: number;
    whitelist: number;
    scanEnabled: boolean;
    lastScanAt: string | null;
    summary: {
      open: number | null;
      open_fake: number | null;
      open_tampered: number | null;
      open_website: number | null;
      open_media: number | null;
      total: number | null;
    };
  } | null;
}

const EMPTY_FACTS: ProtectionFacts = {
  locations: null,
  changes: null,
  alertsOpen: null,
  alertsTotal: null,
  brand: null,
};

function asObject(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" ? (value as Record<string, unknown>) : {};
}

function asCount(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

/**
 * Every card figure comes from a bounded, tenant-scoped Guard read. AllSettled
 * keeps one unavailable endpoint from blanking the other three cards, and null
 * is preserved so a failed call is never shown as a zero.
 */
function useProtectionFacts(wantBrand: boolean) {
  const [facts, setFacts] = useState<ProtectionFacts>(EMPTY_FACTS);

  useEffect(() => {
    let active = true;
    const load = async () => {
      const results = await Promise.allSettled([
        apiFetch("/api/v1/guard/locations"),
        apiFetch(`/api/v1/guard/changes/daily?days=${CHANGES_WINDOW_DAYS}`),
        apiFetch("/api/v1/guard/alerts?status=OPEN&limit=1"),
        apiFetch("/api/v1/guard/alerts?limit=1"),
        wantBrand ? apiFetch("/api/v1/guard/brand") : Promise.resolve(null),
      ]);
      if (!active) return;

      const [locationsRes, changesRes, openRes, totalRes, brandRes] = results;
      const loc = asObject(locationsRes.status === "fulfilled" ? locationsRes.value : null);
      const mode = asObject(loc.mode);
      const totalLocations = asCount(loc.total);
      const locations =
        locationsRes.status === "fulfilled" && totalLocations !== null
          ? {
              total: totalLocations,
              monitored: asCount(mode.monitored_locations) ?? 0,
              enabled: mode.enabled === true,
            }
          : null;

      const changeData = asObject(changesRes.status === "fulfilled" ? changesRes.value : null);
      const changeTotal = asCount(changeData.total);
      const changes =
        changesRes.status === "fulfilled" && changeTotal !== null
          ? { total: changeTotal }
          : null;

      const alertsOpen =
        openRes.status === "fulfilled"
          ? asCount(asObject(openRes.value).total)
          : null;
      const alertsTotal =
        totalRes.status === "fulfilled"
          ? asCount(asObject(totalRes.value).total)
          : null;

      let brand: ProtectionFacts["brand"] = null;
      if (brandRes.status === "fulfilled" && brandRes.value != null) {
        const data = asObject(brandRes.value);
        const summary = asObject(data.alerts_summary);
        const brandInfo = asObject(data.brand);
        const scans = Array.isArray(data.scans) ? data.scans : [];
        const keywords = Array.isArray(data.keywords) ? data.keywords : [];
        const whitelist = Array.isArray(data.whitelist) ? data.whitelist : [];
        const lastScanAt = asObject(scans[0]).created_at;
        brand = {
          scans: scans.length,
          keywords: keywords.length,
          whitelist: whitelist.length,
          scanEnabled: brandInfo.scan_enabled === true,
          lastScanAt: typeof lastScanAt === "string" ? lastScanAt : null,
          summary: {
            open: asCount(summary.open),
            open_fake: asCount(summary.open_fake),
            open_tampered: asCount(summary.open_tampered),
            open_website: asCount(summary.open_website),
            open_media: asCount(summary.open_media),
            total: asCount(summary.total),
          },
        };
      }

      setFacts({ locations, changes, alertsOpen, alertsTotal, brand });
    };
    void load();
    const onChange = () => void load();
    window.addEventListener(GUARD_ALERTS_CHANGED_EVENT, onChange);
    return () => {
      active = false;
      window.removeEventListener(GUARD_ALERTS_CHANGED_EVENT, onChange);
    };
  }, [wantBrand]);

  return facts;
}

function ProtectionInner() {
  const { t, locale } = useI18n();
  const searchParams = useSearchParams();
  const access = useSectionAccess(SECTION);
  const visibleDefs = visibleTabsFor(SECTION, access.features);
  const defaultTab = visibleDefs[0]?.key ?? "alertsCases";
  const rawTab = searchParams.get("tab");
  const urlTab = resolvedUrlTab(rawTab);
  const [openedCard, setOpenedCard] = useState<DashboardTabKey | null>(null);
  // A card click overrides the URL immediately; a new deep link clears it.
  const [override, setOverride] = useState<DashboardTabKey | "" | null>(null);
  useEffect(() => {
    setOverride(null);
  }, [rawTab]);
  const tab: DashboardTabKey | null =
    override !== null ? override || null : urlTab || openedCard;
  const tabDef = SECTION.tabs.find((def) => def.key === tab);
  const tabBlocked =
    !access.packageAllowed || !tabDef || !access.tabAllowed(tabDef.features);
  const branch = searchParams.get("branch") || "";
  const scan = searchParams.get("scan") || "";
  const alert = searchParams.get("alert") || "";
  const view = searchParams.get("view") || "";
  const wantBrand = access.features?.brand_protection === true;
  const facts = useProtectionFacts(wantBrand);
  const hasOpenAlerts = (facts.alertsOpen ?? 0) > 0;

  const openCard = (key: DashboardTabKey) => {
    setOverride(key);
    setOpenedCard(key);
    if (typeof window !== "undefined") {
      window.history.pushState({}, "", sectionHref(SECTION.href, key));
    }
  };
  const goBack = () => {
    setOverride("");
    setOpenedCard(null);
    if (typeof window !== "undefined") {
      window.history.pushState({}, "", SECTION.href);
    }
  };

  if (!access.roleAllowed) return <SectionForbidden />;

  const c = t.ia.protectionCards;
  const locationCoverage =
    facts.locations !== null
      ? `${formatCardFigure(facts.locations.monitored, locale)}/${formatCardFigure(facts.locations.total, locale)}`
      : null;
  const cardsByKey: Partial<Record<DashboardTabKey, SectionOverviewCardData>> = {
    scanningMonitoring: {
      key: "scanningMonitoring",
      title: t.ia.tabs.scanningMonitoring,
      description: c.descriptions.scanningMonitoring,
      stats: [
        { label: c.fakeListingAlerts, value: facts.brand?.summary.open_fake ?? null },
        { label: c.keywordsTracked, value: facts.brand?.keywords ?? null },
        { label: c.scansRun, value: facts.brand?.scans ?? null },
        { label: c.totalAlerts, value: facts.brand?.summary.total ?? null },
      ],
      badge: facts.brand
        ? {
            text: facts.brand.scanEnabled ? c.scanningActive : c.scanningPaused,
            tone: facts.brand.scanEnabled ? "ok" : "warn",
          }
        : undefined,
    },
    branchChanges: {
      key: "branchChanges",
      title: t.ia.tabs.branchChanges,
      description: c.descriptions.branchChanges,
      stats: [
        { label: c.changes30Days, value: facts.changes?.total ?? null },
        { label: c.locationsMonitored, value: locationCoverage },
        {
          label: c.guardMode,
          value: facts.locations
            ? facts.locations.enabled
              ? c.guardOn
              : c.guardOff
            : null,
        },
      ],
    },
    alertsCases: {
      key: "alertsCases",
      title: t.ia.tabs.alertsCases,
      description: c.descriptions.alertsCases,
      stats: [
        {
          label: c.openAlertsLabel,
          value: facts.alertsOpen,
          tone: hasOpenAlerts ? "danger" : undefined,
        },
        { label: c.totalAlerts, value: facts.alertsTotal },
        { label: c.fakeListingAlerts, value: facts.brand?.summary.open_fake ?? null },
      ],
      dot: hasOpenAlerts,
    },
    info: {
      key: "info",
      title: t.ia.tabs.info,
      description: c.descriptions.info,
      stats: [
        { label: c.protectionLayers, value: 3 },
        { label: c.locationsMonitored, value: locationCoverage },
        {
          label: c.guardMode,
          value: facts.locations
            ? facts.locations.enabled
              ? c.guardOn
              : c.guardOff
            : null,
        },
        { label: c.totalAlerts, value: facts.alertsTotal },
      ],
    },
  };

  return (
    <div className="team-ui flex h-full min-h-0 flex-col overflow-hidden bg-[var(--ui-page)]">
      <div className="shrink-0 px-4 pb-3 pt-3 sm:px-6 sm:pb-4 sm:pt-6">
        <h1 className="text-[18px] font-bold tracking-tight text-[var(--ui-text)] sm:text-[22px]">
          {t.ia.sections.protection}
        </h1>
        <p className="mt-0.5 hidden max-w-2xl text-[12px] leading-relaxed text-[var(--ui-ink-2)] sm:block sm:text-[13px]">
          {t.ia.subtitles?.protection ?? ""}
        </p>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto px-4 pb-6 sm:px-6">
        {!tab ? (
          <div
            aria-label={t.ia.sections.protection}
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
                  dotLabel={card.dot ? t.ia.openAlerts : undefined}
                />
              ) : null;
            })}
          </div>
        ) : (
          <div>
            <SectionBackButton label={c.back} onClick={goBack} />
            {tabBlocked ? (
              <SectionUpgradeCard
                sectionLabel={
                  access.packageAllowed ? t.ia.tabs[tab] : t.ia.sections.protection
                }
              />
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
