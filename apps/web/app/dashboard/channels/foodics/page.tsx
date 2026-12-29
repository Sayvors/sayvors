"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import FoodicsAnalytics from "@/components/integrations/FoodicsAnalytics";
import FoodicsBranches from "@/components/integrations/FoodicsBranches";
import FoodicsCard from "@/components/integrations/FoodicsCard";
import FoodicsMenu from "@/components/integrations/FoodicsMenu";
import FoodicsProducts from "@/components/integrations/FoodicsProducts";
import { useI18n } from "@/lib/i18n/I18nProvider";

/**
 * The Foodics hub: analytics, branch mapping and connection settings, in
 * the same shell as the Facebook, Instagram, WhatsApp and X hubs.
 */

const COPY = {
  en: {
    back: "Channels",
    title: "Foodics POS",
    sub: "Your restaurant's numbers, the branch mapping, and the connection.",
    tabs: {
      overview: "Overview",
      branches: "Branches",
      products: "Products",
      menu: "Menu",
      settings: "Settings",
    },
  },
  ar: {
    back: "القنوات",
    title: "Foodics POS",
    sub: "أرقام مطعمك، ومطابقة الفروع، والاتصال.",
    tabs: {
      overview: "نظرة عامة",
      branches: "الفروع",
      products: "المنتجات",
      menu: "القائمة",
      settings: "الإعدادات",
    },
  },
};

export type FoodicsTab = "overview" | "branches" | "products" | "menu" | "settings";
const ALL_TABS: FoodicsTab[] = ["overview", "branches", "products", "menu", "settings"];

export interface FoodicsPageProps {
  /** Tab selected when the surface opens (deep link / Settings view). */
  initialTab?: FoodicsTab;
  /** Restrict the hub to the tabs that belong on this surface. */
  availableTabs?: FoodicsTab[];
  /** Embedded in Settings: hide the standalone back link. */
  embedded?: boolean;
}

export default function FoodicsPage({
  initialTab,
  availableTabs,
  embedded = false,
}: FoodicsPageProps = {}) {
  const { locale } = useI18n();
  const copy = COPY[locale === "ar" ? "ar" : "en"];
  const tabs = availableTabs && availableTabs.length > 0 ? availableTabs : ALL_TABS;
  const resolveTab = (value: string | null | undefined): FoodicsTab | null =>
    value && (tabs as string[]).includes(value) ? (value as FoodicsTab) : null;
  const [tab, setTab] = useState<FoodicsTab>(
    () => resolveTab(initialTab) ?? tabs[0],
  );

  // Keep the active tab valid when Settings switches view or narrows tabs.
  useEffect(() => {
    const next = resolveTab(initialTab);
    if (next) setTab(next);
  }, [initialTab, availableTabs]); // eslint-disable-line react-hooks/exhaustive-deps

  // Standalone route keeps legacy ?tab=... bookmarks working when rendered
  // directly (middleware redirects handled the new IA destinations).
  useEffect(() => {
    if (embedded) return;
    try {
      const params = new URLSearchParams(window.location.search);
      const next = resolveTab(params.get("tab") ?? params.get("view"));
      if (next) setTab(next);
    } catch {
      /* non-browser */
    }
  }, [embedded]); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div className="team-ui h-full overflow-y-auto">
      <div className="w-full px-4 py-4 sm:px-6 sm:py-6">
        {!embedded && (
          <Link
            href="/dashboard/settings?tab=connections"
            className="text-[11.5px] font-semibold text-ink/65 transition hover:text-ink dark:text-fog/65 dark:hover:text-fog"
          >
            ← {copy.back}
          </Link>
        )}

        <header className={embedded ? "flex items-center gap-3" : "mt-2 flex items-center gap-3"}>
          <span
            aria-hidden
            className="flex h-11 w-11 shrink-0 items-center justify-center rounded-[8px] bg-[#EF4B24]/10 text-[17px] font-black text-[#EF4B24]"
          >
            F
          </span>
          <div className="min-w-0">
            <h1 className="truncate text-[17px] font-bold leading-tight text-[var(--ui-text)]">
              {copy.title}
            </h1>
            <p className="mt-0.5 truncate text-[12.5px] leading-snug text-[var(--ui-ink-2)]">
              {copy.sub}
            </p>
          </div>
        </header>

        <nav
          aria-label={copy.title}
          className="mt-4 overflow-x-auto"
        >
          <ul className="flex min-w-max gap-1 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)] p-1">
            {tabs.map((key) => (
              <li key={key}>
                <button
                  type="button"
                  onClick={() => setTab(key)}
                  aria-current={tab === key ? "page" : undefined}
                  className={`rounded-[6px] px-3 py-2 text-[12.5px] font-semibold transition ${
                    tab === key
                      ? "bg-[var(--ui-surface)] text-[var(--ui-text)] shadow-[0_1px_2px_rgba(61,29,110,0.16)]"
                      : "text-[var(--ui-ink-2)] hover:text-[var(--ui-text)]"
                  }`}
                >
                  {copy.tabs[key]}
                </button>
              </li>
            ))}
          </ul>
        </nav>

        <div className="mt-5">
          {tab === "overview" && <FoodicsAnalytics />}
          {tab === "branches" && <FoodicsBranches />}
          {tab === "products" && <FoodicsProducts />}
          {tab === "menu" && <FoodicsMenu />}
          {tab === "settings" && <FoodicsCard />}
        </div>
      </div>
    </div>
  );
}
