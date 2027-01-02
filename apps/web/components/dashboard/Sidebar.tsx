"use client";

import Image from "next/image";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { useI18n } from "@/lib/i18n/I18nProvider";
import { getBudget, getEntitlements, type Budget } from "@/lib/api-billing";
import { queryKeys } from "@/lib/query-keys";
import { useTeamContext } from "@/lib/use-team-context";
import { HIDE_PRICING, hasGrantedPilotFeature } from "@/lib/pilot-pricing";
import {
  DASHBOARD_SECTIONS,
  dashboardRoleTier,
  isSectionVisible,
  roleAtLeast,
  sectionForPath,
  type DashboardSectionKey,
} from "@/lib/dashboard-ia";

/** The six primary sections + Settings. Every section is a single home for
 *  its features; old routes redirect into the right tab/filter. */
const SECTION_LABELS: Record<DashboardSectionKey | "settings", keyof ReturnType<typeof useI18n>["t"]["ia"]["sections"]> = {
  today: "today",
  customers: "customers",
  branches: "branches",
  protection: "protection",
  growth: "growth",
  reports: "reports",
  settings: "settings",
};

const SETTINGS_HREF = "/dashboard/settings";
const HELP_HREF = "/dashboard/help";

function isActivePath(pathname: string, href: string): boolean {
  if (href === "/dashboard") return pathname === "/dashboard";
  return pathname === href || pathname.startsWith(`${href}/`);
}

export default function Sidebar() {
  const [collapsed, setCollapsed] = useState(false);
  const [isMobile, setIsMobile] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(false);

  useEffect(() => {
    const mq = window.matchMedia("(max-width: 767px)");
    const apply = () => {
      setIsMobile(mq.matches);
      if (!mq.matches) setDrawerOpen(false);
    };
    apply();
    mq.addEventListener("change", apply);
    return () => mq.removeEventListener("change", apply);
  }, []);

  useEffect(() => {
    const handler = () => setDrawerOpen(true);
    window.addEventListener("open-nav-drawer", handler);
    return () => window.removeEventListener("open-nav-drawer", handler);
  }, []);

  useEffect(() => {
    if (!drawerOpen) return;
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = prev;
    };
  }, [drawerOpen]);

  useEffect(() => {
    if (!drawerOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setDrawerOpen(false);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [drawerOpen]);

  const pathname = usePathname();
  const { t, dir } = useI18n();

  const { data: entitlements } = useQuery({
    queryKey: queryKeys.billing.entitlements(),
    queryFn: getEntitlements,
  });
  const features = entitlements?.features;
  const { data: teamContext } = useTeamContext();
  const tier = dashboardRoleTier(teamContext);

  // The sidebar is a route list; each page owns its own tabs. Features the
  // package does not include disappear from navigation (one contextual
  // upgrade card lives inside the section itself). Unknown features/loading
  // never hide anything.
  const sections = DASHBOARD_SECTIONS.filter((section) =>
    isSectionVisible(section, tier, features),
  );
  const showSettings = roleAtLeast(tier, "owner");

  useEffect(() => {
    setDrawerOpen(false);
  }, [pathname]);

  // The channel/inbox surfaces are reading-heavy; keep the rail collapsed
  // there so the workspace gets the width.
  useEffect(() => {
    if (
      pathname.startsWith("/dashboard/channels") ||
      pathname.startsWith("/dashboard/inbox")
    ) {
      setCollapsed(true);
    }
  }, [pathname]);

  const rail = collapsed && !isMobile;
  const activeSection = sectionForPath(pathname);
  const settingsActive = pathname === SETTINGS_HREF || pathname.startsWith(`${SETTINGS_HREF}/`);
  const helpActive = pathname === HELP_HREF || pathname.startsWith(`${HELP_HREF}/`);

  return (
    <>
      {drawerOpen && (
        <button
          onClick={() => setDrawerOpen(false)}
          aria-label={t.nav.closeMenu}
          tabIndex={-1}
          className="fixed inset-0 z-40 bg-black/50 md:hidden"
        />
      )}

      <aside
        id="dashboard-sidebar"
        aria-hidden={isMobile && !drawerOpen ? true : undefined}
        inert={isMobile && !drawerOpen}
        className={`flex shrink-0 flex-col bg-white text-ink ring-1 ring-ink/[0.06] transition-all duration-200 dark:bg-[#1d1636] dark:text-fog dark:ring-white/[0.08] ${
          isMobile
            ? `fixed inset-y-2 start-2 z-50 w-[264px] rounded-[8px] shadow-2xl ${
                drawerOpen ? "translate-x-0" : dir === "rtl" ? "translate-x-[calc(100%+8px)]" : "-translate-x-[calc(100%+8px)]"
              }`
            : `relative my-2 ms-2 h-[calc(100vh-1rem)] rounded-[8px] shadow-[0_18px_44px_-34px_rgba(26,18,48,0.45)] dark:shadow-none ${collapsed ? "w-[64px]" : "w-[236px]"}`
        }`}
      >
        <div className={`flex h-14 shrink-0 items-center ${rail ? "justify-center" : "gap-2.5 px-4"}`}>
          {rail ? (
            <Link
              href="/dashboard"
              aria-label="Sayvors"
              className="rounded-[8px] outline-none focus-visible:ring-2 focus-visible:ring-violet-soft/70"
            >
              <Image src="/Sayvors_Icon_Rail.png" alt="" width={29} height={24} className="h-[24px] w-auto" />
            </Link>
          ) : (
            <>
              <Link
                href="/dashboard"
                aria-label="Sayvors"
                dir="ltr"
                className="flex items-center rounded-[8px] outline-none focus-visible:ring-2 focus-visible:ring-violet-soft/70"
              >
                <Image src="/Sayvors_Wordmark_Light.png" alt="" width={132} height={23} className="h-auto w-[132px] dark:hidden" />
                <Image src="/Sayvors_Wordmark_Dark.png" alt="" width={132} height={23} className="hidden h-auto w-[132px] dark:block" />
              </Link>
              <button
                onClick={() => setDrawerOpen(false)}
                aria-label={t.nav.closeMenu}
                className="ms-auto flex h-8 w-8 items-center justify-center rounded-full text-ink/60 outline-none transition hover:bg-ink/[0.06] hover:text-ink focus-visible:ring-2 focus-visible:ring-deep-violet/40 md:hidden dark:text-fog/60 dark:hover:bg-fog/[0.08] dark:hover:text-fog dark:focus-visible:ring-violet-soft/70"
              >
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" className="h-4 w-4">
                  <path d="M6 6l12 12M18 6L6 18" />
                </svg>
              </button>
            </>
          )}
        </div>

        <nav
          className={`flex-1 overflow-y-auto pb-2 pt-1 ${rail ? "px-2" : "px-3"}`}
          aria-label={t.nav.mainNavigation}
        >
          <div className="space-y-0.5">
            {sections.map((section) => (
              <NavRow
                key={section.key}
                href={section.href}
                active={activeSection === section.key}
                rail={rail}
                label={t.ia.sections[SECTION_LABELS[section.key]]}
                pilot={hasGrantedPilotFeature(section.pilotKeys, features)}
                icon={<SectionIcon section={section.key} />}
                dataTour={`nav-${section.key}`}
              />
            ))}
          </div>

          <div className="mt-2 space-y-0.5 border-t border-ink/[0.06] pt-2 dark:border-fog/[0.06]">
            {showSettings && (
              <NavRow
                href={SETTINGS_HREF}
                active={settingsActive}
                rail={rail}
                label={t.ia.sections.settings}
                icon={<GearIcon />}
                dataTour="nav-settings"
              />
            )}
            <NavRow
              href={HELP_HREF}
              active={helpActive}
              rail={rail}
              label={t.nav.helpGuides}
              icon={<HelpIcon />}
              dataTour="nav-help"
            />
          </div>
        </nav>

        <div className={`shrink-0 pb-1 ${rail ? "px-2" : "px-3"}`}>
          <UsageCard rail={rail} />
        </div>

        <button
          type="button"
          onClick={() => setCollapsed((prev) => !prev)}
          aria-label={collapsed ? t.nav.expand : t.nav.collapse}
          aria-expanded={!collapsed}
          title={collapsed ? t.nav.expand : t.nav.collapse}
          className="absolute top-1/2 -end-3 z-20 hidden h-7 w-7 -translate-y-1/2 items-center justify-center rounded-full border border-ink/[0.10] bg-white text-ink/60 shadow-[0_6px_16px_-8px_rgba(26,18,48,0.55)] outline-none transition hover:border-deep-violet/30 hover:text-deep-violet focus-visible:ring-2 focus-visible:ring-deep-violet/40 focus-visible:ring-offset-2 focus-visible:ring-offset-white md:flex dark:border-white/[0.14] dark:bg-[#241a42] dark:text-fog/70 dark:hover:text-violet-soft dark:focus-visible:ring-violet-soft/70 dark:focus-visible:ring-offset-[#1d1636]"
        >
          <ChevronIcon className={`h-3.5 w-3.5 transition-transform rtl:-scale-x-100 ${collapsed ? "-rotate-90" : "rotate-90"}`} />
        </button>
      </aside>
    </>
  );
}

function NavRow({
  href,
  active,
  rail,
  label,
  icon,
  dataTour,
  pilot = false,
}: {
  href: string;
  active: boolean;
  rail: boolean;
  label: string;
  icon: ReactNode;
  dataTour?: string;
  pilot?: boolean;
}) {
  const { t } = useI18n();
  return (
    <Link
      href={href}
      data-tour={dataTour}
      aria-current={active ? "page" : undefined}
      title={rail ? label : undefined}
      className={`group relative flex h-9 items-center rounded-full text-[13px] font-medium outline-none transition focus-visible:ring-2 focus-visible:ring-deep-violet/40 focus-visible:ring-offset-2 focus-visible:ring-offset-white dark:focus-visible:ring-violet-soft/70 dark:focus-visible:ring-offset-[#1d1636] ${
        rail ? "justify-center px-0" : "gap-2.5 px-3"
      } ${
        active
          ? "bg-violet-soft font-semibold text-ink shadow-sm shadow-deep-violet/10 dark:shadow-black/20"
          : "text-ink/65 hover:bg-ink/[0.05] hover:text-ink dark:text-fog/65 dark:hover:bg-fog/[0.06] dark:hover:text-fog"
      }`}
    >
      <span
        aria-hidden
        className={`shrink-0 transition-colors ${
          active ? "text-ink" : "text-ink/65 group-hover:text-ink/80 dark:text-fog/65 dark:group-hover:text-fog/80"
        }`}
      >
        {icon}
      </span>
      <span className={rail ? "sr-only" : "flex-1 truncate"}>{label}</span>
      {pilot && !rail && (
        <span className="rounded-full bg-amber-100 px-1.5 py-0.5 text-[9px] font-bold uppercase tracking-wide text-amber-800 dark:bg-amber-900/30 dark:text-amber-300">
          {t.ia.pilotLabel}
        </span>
      )}
    </Link>
  );
}

function SectionIcon({ section }: { section: DashboardSectionKey }) {
  if (section === "today") {
    return (
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" className="h-[18px] w-[18px]">
        <circle cx="12" cy="12" r="4" />
        <path d="M12 2.5v2M12 19.5v2M4.6 4.6l1.4 1.4M18 18l1.4 1.4M2.5 12h2M19.5 12h2M4.6 19.4L6 18M18 6l1.4-1.4" />
      </svg>
    );
  }
  if (section === "customers") {
    return (
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" className="h-[18px] w-[18px]">
        <path d="M17 21v-2a4 4 0 00-4-4H6a4 4 0 00-4 4v2" />
        <circle cx="9.5" cy="7" r="4" />
        <path d="M22 21v-2a4 4 0 00-3-3.87M16 3.13a4 4 0 010 7.75" />
      </svg>
    );
  }
  if (section === "branches") {
    return (
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" className="h-[18px] w-[18px]">
        <path d="M20 10c0 6-8 12-8 12S4 16 4 10a8 8 0 0116 0Z" />
        <circle cx="12" cy="10" r="2.5" />
      </svg>
    );
  }
  if (section === "protection") {
    return (
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" className="h-[18px] w-[18px]">
        <path d="M12 3l7 3v5c0 4.5-2.9 8.2-7 10-4.1-1.8-7-5.5-7-10V6l7-3z" />
        <path d="M8.8 12.2l2.1 2.1 4.3-4.4" />
      </svg>
    );
  }
  if (section === "growth") {
    return (
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" className="h-[18px] w-[18px]">
        <path d="M4 20V10M10 20V4M16 20v-7M22 20H2" />
        <path d="M4 8l5-4 4 5 7-6" />
      </svg>
    );
  }
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" className="h-[18px] w-[18px]">
      <path d="M7 3.5h7l4 4V20.5H7z" />
      <path d="M14 3.5v4h4" />
      <path d="M10 12.5h5M10 16h5M10 9h2" />
    </svg>
  );
}

function GearIcon() {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" className="h-[18px] w-[18px]">
      <circle cx="12" cy="12" r="3" />
      <path d="M12 2.5v3M12 18.5v3M4.2 4.2l2.1 2.1M17.7 17.7l2.1 2.1M2.5 12h3M18.5 12h3M4.2 19.8l2.1-2.1M17.7 6.3l2.1-2.1" />
    </svg>
  );
}

function HelpIcon() {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" className="h-[18px] w-[18px]">
      <circle cx="12" cy="12" r="9" />
      <path d="M9.2 9.2a3 3 0 1 1 4.8 2.4c-.9.7-2 1.2-2 2.6" />
      <circle cx="12" cy="17.4" r=".7" fill="currentColor" stroke="none" />
    </svg>
  );
}

function ChevronIcon({ className = "" }: { className?: string }) {
  return (
    <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden>
      <path d="M4 6l4 4 4-4" />
    </svg>
  );
}

function ArrowUpRightIcon({ className = "h-4 w-4" }: { className?: string }) {
  return (
    <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" className={className} aria-hidden>
      <path d="M5 11L11 5M6 5h5v5" />
    </svg>
  );
}

function UsageCard({ rail }: { rail: boolean }) {
  const { t } = useI18n();
  const [budget, setBudget] = useState<Budget | null>(null);
  const [failed, setFailed] = useState(false);
  const usageHref = "/dashboard/settings?tab=planBilling&view=usage";
  const billingHref = "/dashboard/settings?tab=planBilling&view=billing";

  useEffect(() => {
    let cancelled = false;
    getBudget()
      .then((b) => {
        if (!cancelled) setBudget(b);
      })
      .catch(() => {
        if (!cancelled) setFailed(true);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const planNames: Record<string, string> = {
    "free-trial": "Free Trial",
    free: t.sidebar.freePlan,
    starter: "Starter",
    pro: "Pro",
    growth: "Growth",
    enterprise: "Enterprise",
  };
  const planName = budget ? planNames[budget.plan] || budget.plan : "";
  const hasPlan = !!budget && budget.plan !== "free";
  const hasCredit = (budget?.balance_cents ?? 0) > 0;
  // The top plan has nothing to upgrade to — never show an upgrade line there.
  const isTopPlan = budget?.plan === "enterprise";
  const planLabel = hasPlan ? t.sidebar.managePlan : t.sidebar.upgradePlan;

  if (rail) {
    return (
      <Link
        href={billingHref}
        title={planLabel}
        aria-label={planLabel}
        className="flex h-10 w-full items-center justify-center rounded-[8px] bg-violet-soft text-ink outline-none transition hover:bg-violet-soft/90 focus-visible:ring-2 focus-visible:ring-violet-soft/70 focus-visible:ring-offset-2 focus-visible:ring-offset-white dark:focus-visible:ring-offset-[#1d1636]"
      >
        <ArrowUpRightIcon />
      </Link>
    );
  }

  if (failed) {
    return (
      <Link
        href={usageHref}
        className="flex items-center justify-between rounded-[8px] bg-violet-soft px-3 py-3 text-ink outline-none transition hover:bg-violet-soft/90 focus-visible:ring-2 focus-visible:ring-violet-soft/70"
      >
        <span className="text-[12px] font-semibold">{t.sidebar.viewUsage}</span>
        <ArrowUpRightIcon className="h-3.5 w-3.5" />
      </Link>
    );
  }

  return (
    <div className="relative overflow-hidden rounded-[8px] bg-violet-soft p-3 text-ink">
      <div className="flex items-start justify-between gap-2">
        <p className="pt-0.5 text-[10px] font-semibold text-ink">{t.sidebar.plan}</p>
        <Link
          href={billingHref}
          aria-label={planLabel}
          title={planLabel}
          className="-me-1 -mt-1 flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-white text-ink shadow-sm outline-none transition hover:bg-fog focus-visible:ring-2 focus-visible:ring-ink/30"
        >
          <ArrowUpRightIcon className="h-3.5 w-3.5" />
        </Link>
      </div>
      {budget ? (
        <div className="mt-0.5">
          <Link
            href={usageHref}
            aria-label={t.sidebar.viewUsage}
            className="block truncate rounded-[8px] text-[15px] font-bold leading-tight outline-none focus-visible:ring-2 focus-visible:ring-ink/30"
          >
            {planName}
          </Link>
          <Link
            href={hasPlan ? usageHref : billingHref}
            className="mt-0.5 block truncate rounded-[8px] text-[10.5px] font-medium tabular-nums text-ink outline-none transition hover:text-ink/80 focus-visible:ring-2 focus-visible:ring-ink/30"
          >
            {HIDE_PRICING || isTopPlan
              ? t.sidebar.viewUsage
              : hasCredit
                ? `$${budget.balance_dollars.toFixed(2)} ${t.sidebar.creditLeft}`
                : t.sidebar.freeHint}
          </Link>
        </div>
      ) : (
        <span className="mt-1 block h-7 w-3/4 animate-pulse rounded bg-ink/10" />
      )}
      <span aria-hidden className="pointer-events-none absolute bottom-2 end-3 flex flex-col items-end gap-[3px] opacity-20">
        <span className="block h-[2px] w-4 rounded-full bg-ink" />
        <span className="block h-[2px] w-3 rounded-full bg-ink" />
        <span className="block h-[2px] w-2 rounded-full bg-ink" />
      </span>
    </div>
  );
}
