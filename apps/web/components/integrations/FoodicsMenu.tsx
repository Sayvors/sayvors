"use client";

import { useEffect, useState } from "react";

import { apiFetch } from "@/lib/api-rag";
import PlanRequiredCard from "@/components/billing/PlanRequiredCard";
import { isEntitlementError } from "@/lib/entitlements";
import { useI18n } from "@/lib/i18n/I18nProvider";

/**
 * The synced menu, grouped by Foodics category - the customer-facing view of
 * what the assistant knows. Reads the mirror only (no live Foodics call).
 */

interface MenuItem {
  foodics_product_id: string;
  name: string;
  price: number | null;
  currency: string | null;
  in_stock: boolean;
}

interface Group {
  category: string;
  items: MenuItem[];
}

const COPY = {
  en: {
    title: "Menu",
    sub: "Your Foodics menu as customers would read it - grouped by category, with today's availability.",
    empty: "Nothing in the menu yet. It appears after the first Foodics menu sync.",
    soldOut: "Sold out",
    loadFail: "Could not load the menu.",
    other: "Other",
    items: "{n} items",
  },
  ar: {
    title: "القائمة",
    sub: "قائمة Foodics كما يقرأها العميل — مجمّعة حسب التصنيف مع توفر اليوم.",
    empty: "القائمة فارغة بعد. تظهر بعد أول مزامنة لقائمة Foodics.",
    soldOut: "غير متوفر",
    loadFail: "تعذّر تحميل القائمة.",
    other: "أخرى",
    items: "{n} صنفاً",
  },
};

export default function FoodicsMenu() {
  const { locale } = useI18n();
  const copy = COPY[locale === "ar" ? "ar" : "en"];
  const [groups, setGroups] = useState<Group[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [lockedFeature, setLockedFeature] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    apiFetch("/api/v1/integrations/foodics/menu").then(
      (data) => {
        if (!cancelled) setGroups(((data as { groups?: Group[] }).groups ?? []) as Group[]);
      },
      (e: unknown) => {
        if (!cancelled) {
          if (isEntitlementError(e)) {
            setLockedFeature(e.feature ?? "integrations_api");
          } else {
            setGroups([]);
            setError(e instanceof Error ? e.message : copy.loadFail);
          }
        }
      },
    );
    return () => {
      cancelled = true;
    };
  }, [copy.loadFail]);

  if (lockedFeature) {
    return <PlanRequiredCard feature={lockedFeature} />;
  }

  const money = (item: MenuItem) =>
    item.price === null
      ? "—"
      : `${new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 }).format(item.price)}${item.currency ? ` ${item.currency}` : ""}`;

  return (
    <section className="rounded-[8px] border border-ink/[0.06] bg-white p-4 dark:border-fog/[0.07] dark:bg-ink sm:p-5">
      <h2 className="text-[15px] font-semibold text-[var(--ui-text)]">{copy.title}</h2>
      <p className="mt-0.5 text-[11.5px] text-[var(--ui-ink-2)]">{copy.sub}</p>

      {error && (
        <p role="alert" className="mt-3 rounded-[8px] bg-red-50 px-3 py-2 text-[12px] font-semibold text-red-700 ring-1 ring-red-200">
          {error}
        </p>
      )}

      {groups === null ? (
        <div className="mt-4 space-y-2" aria-hidden>
          {[0, 1].map((i) => (
            <div key={i} className="h-20 animate-pulse rounded-[8px] bg-[var(--ui-sunken)]" />
          ))}
        </div>
      ) : groups.length === 0 ? (
        <p className="mt-4 rounded-[8px] bg-ink/[0.03] px-3 py-4 text-center text-[12px] text-ink/65 dark:bg-fog/[0.05] dark:text-fog/65">
          {copy.empty}
        </p>
      ) : (
        <div className="mt-4 space-y-4">
          {groups.map((group) => (
            <section key={group.category}>
              <div className="flex items-baseline justify-between gap-2 border-b border-ink/[0.07] pb-1 dark:border-fog/[0.08]">
                <h3 className="text-[12px] font-bold uppercase tracking-[0.08em] text-[var(--ui-text)]">
                  {group.category === "Other" ? copy.other : group.category}
                </h3>
                <span className="text-[10.5px] tabular-nums text-[var(--ui-ink-2)]">
                  {copy.items.replace("{n}", String(group.items.length))}
                </span>
              </div>
              <ul className="mt-1.5">
                {group.items.map((item) => (
                  <li key={item.foodics_product_id} className="flex items-center gap-2 py-1 text-[12.5px]">
                    <span className={`min-w-0 flex-1 truncate ${item.in_stock ? "text-[var(--ui-text)]" : "text-[var(--ui-ink-2)] line-through"}`}>
                      {item.name}
                    </span>
                    {!item.in_stock && (
                      <span className="shrink-0 rounded-full bg-amber-500/10 px-1.5 py-0.5 text-[9px] font-bold uppercase text-amber-700 dark:text-amber-400">
                        {copy.soldOut}
                      </span>
                    )}
                    <span className="shrink-0 tabular-nums font-semibold text-[var(--ui-text)]">
                      {money(item)}
                    </span>
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </div>
      )}
    </section>
  );
}
