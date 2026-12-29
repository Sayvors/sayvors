"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { apiFetch } from "@/lib/api-rag";
import PlanRequiredCard from "@/components/billing/PlanRequiredCard";
import { isEntitlementError } from "@/lib/entitlements";
import { useI18n } from "@/lib/i18n/I18nProvider";

/**
 * Foodics cards: KPIs, revenue trend, top items and peak hours.
 *
 * Everything is aggregated server-side from our POS cache, so the page never
 * calls Foodics. When the tenant has no Foodics connection the whole section
 * collapses into one connect state - never a grid of empty cards.
 */

interface Point {
  date: string;
  orders: number;
  revenue: number;
}

interface AnalyticsOut {
  connected: boolean;
  status?: string;
  days: number;
  overview: {
    orders_today: number;
    revenue_today: number;
    orders_yesterday: number;
    revenue_yesterday: number;
    live_queue: number;
    new_customers_week: number;
    menu_unavailable: number;
  };
  series: Point[];
  top_items: { name: string; quantity: number; revenue: number }[];
  peak_hours: number[];
}

const COPY = {
  en: {
    title: "Foodics analytics",
    sub: "Orders, revenue, best sellers and busy hours - read from your synced POS data.",
    notConnected: "Foodics is not connected yet. Connect it to see your restaurant's numbers.",
    connect: "Connect Foodics",
    loadFail: "Could not load the Foodics cards.",
    retry: "Retry",
    ordersToday: "Orders today",
    revenueToday: "Revenue today",
    liveQueue: "Open orders",
    newCustomers: "New customers · 7d",
    menuUnavailable: "Unavailable menu items",
    vsYesterday: "vs {n} yesterday",
    revenueTrend: "Revenue trend",
    topItems: "Best sellers",
    peakHours: "Busiest hours",
    noOrders: "No orders in this window yet.",
    qty: "{n} sold",
    emptyHint: "Orders appear here as Foodics sends them (or after the first backfill).",
  },
  ar: {
    title: "تحليلات Foodics",
    sub: "الطلبات والإيراد والأكثر مبيعاً وساعات الذروة — من بيانات نقاط البيع المتزامنة.",
    notConnected: "Foodics غير متصل بعد. اربطه لترى أرقام مطعمك.",
    connect: "ربط Foodics",
    loadFail: "تعذّر تحميل بطاقات Foodics.",
    retry: "إعادة المحاولة",
    ordersToday: "طلبات اليوم",
    revenueToday: "إيراد اليوم",
    liveQueue: "طلبات مفتوحة",
    newCustomers: "عملاء جدد · 7 أيام",
    menuUnavailable: "أصناف غير متوفرة",
    vsYesterday: "مقابل {n} أمس",
    revenueTrend: "اتجاه الإيراد",
    topItems: "الأكثر مبيعاً",
    peakHours: "أكثر الساعات ازدحاماً",
    noOrders: "لا توجد طلبات في هذه الفترة بعد.",
    qty: "{n} مبيعاً",
    emptyHint: "تظهر الطلبات هنا عند إرسال Foodics لها (أو بعد أول مزامنة).",
  },
};

type Copy = (typeof COPY)["en"];

function money(value: number): string {
  return new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 }).format(value);
}

function Bars({
  values,
  labels,
  tone = "bg-deep-violet",
  ariaLabel,
}: {
  values: number[];
  labels: string[];
  tone?: string;
  ariaLabel: string;
}) {
  const max = Math.max(1, ...values);
  return (
    <div>
      <div className="flex h-24 items-end gap-[2px]" role="img" aria-label={ariaLabel}>
        {values.map((value, index) => (
          <span
            key={index}
            title={`${labels[index] ?? index}: ${value}`}
            className={`min-h-[2px] flex-1 rounded-t-[2px] ${tone} ${value === 0 ? "opacity-20" : ""}`}
            style={{ height: `${Math.max(2, (value / max) * 100)}%` }}
          />
        ))}
      </div>
      <div className="mt-1 flex justify-between text-[9.5px] tabular-nums text-ink/65 dark:text-fog/65">
        <span>{labels[0]}</span>
        <span>{labels[labels.length - 1]}</span>
      </div>
    </div>
  );
}

function Kpi({ label, value, note }: { label: string; value: string; note?: string }) {
  return (
    <div className="rounded-[8px] border border-ink/[0.06] bg-white px-3.5 py-3 dark:border-fog/[0.07] dark:bg-ink">
      <p className="text-[9.5px] font-bold uppercase tracking-[0.1em] text-ink/65 dark:text-fog/65">
        {label}
      </p>
      <p className="mt-1 text-[19px] font-bold leading-none tabular-nums text-ink dark:text-fog">
        {value}
      </p>
      {note && <p className="mt-1 text-[10.5px] text-ink/65 dark:text-fog/65">{note}</p>}
    </div>
  );
}

export default function FoodicsAnalytics({ days = 30 }: { days?: number }) {
  const { locale } = useI18n();
  const copy = COPY[locale === "ar" ? "ar" : "en"] as Copy;
  const [data, setData] = useState<AnalyticsOut | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [lockedFeature, setLockedFeature] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    apiFetch(`/api/v1/integrations/foodics/analytics?days=${days}`).then(
      (out) => {
        if (!cancelled) setData(out as AnalyticsOut);
      },
      (e: unknown) => {
        if (cancelled) return;
        if (isEntitlementError(e)) {
          setLockedFeature(e.feature ?? "integrations_api");
        } else {
          setError(e instanceof Error ? e.message : copy.loadFail);
        }
      },
    );
    return () => {
      cancelled = true;
    };
  }, [days, copy.loadFail]);

  if (lockedFeature) {
    return <PlanRequiredCard feature={lockedFeature} />;
  }
  if (error) {
    return (
      <div role="alert" className="rounded-[8px] bg-red-50 px-3 py-2.5 text-[12px] font-semibold text-red-700 ring-1 ring-red-200">
        {error}
      </div>
    );
  }
  if (data === null) {
    return (
      <div className="grid gap-2 sm:grid-cols-4" aria-hidden>
        {[0, 1, 2, 3].map((i) => (
          <div key={i} className="h-20 animate-pulse rounded-[8px] bg-[var(--ui-sunken)]" />
        ))}
      </div>
    );
  }
  if (!data.connected) {
    return (
      <div className="rounded-[8px] border border-dashed border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-4 py-8 text-center">
        <p className="text-[13px] font-semibold text-[var(--ui-text)]">{copy.notConnected}</p>
        <Link
          href="/dashboard/settings?tab=connections&channel=foodics&view=settings"
          className="mt-3 inline-block rounded-[8px] bg-deep-violet px-4 py-2 text-[12px] font-semibold text-white"
        >
          {copy.connect}
        </Link>
      </div>
    );
  }

  const overview = data.overview;
  const hourLabels = Array.from({ length: 24 }, (_, h) => `${String(h).padStart(2, "0")}:00`);
  const hasOrders = data.series.some((p) => p.orders > 0);

  return (
    <div className="space-y-4">
      <div>
        <h2 className="text-[15px] font-semibold text-[var(--ui-text)]">{copy.title}</h2>
        <p className="mt-0.5 text-[11.5px] text-[var(--ui-ink-2)]">{copy.sub}</p>
      </div>

      <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
        <Kpi
          label={copy.ordersToday}
          value={String(overview.orders_today)}
          note={copy.vsYesterday.replace("{n}", String(overview.orders_yesterday))}
        />
        <Kpi
          label={copy.revenueToday}
          value={money(overview.revenue_today)}
          note={copy.vsYesterday.replace("{n}", money(overview.revenue_yesterday))}
        />
        <Kpi label={copy.liveQueue} value={String(overview.live_queue)} />
        <Kpi label={copy.newCustomers} value={String(overview.new_customers_week)} />
      </div>

      {overview.menu_unavailable > 0 && (
        <p className="rounded-[8px] bg-amber-50 px-3 py-2 text-[11.5px] font-semibold text-amber-800 ring-1 ring-amber-200 dark:bg-amber-500/10 dark:text-amber-300">
          {copy.menuUnavailable}: {overview.menu_unavailable}
        </p>
      )}

      {hasOrders ? (
        <>
          <div className="grid gap-3 lg:grid-cols-2">
            <section className="rounded-[8px] border border-ink/[0.06] bg-white p-3.5 dark:border-fog/[0.07] dark:bg-ink">
              <p className="text-[11px] font-bold uppercase tracking-[0.1em] text-ink/65 dark:text-fog/65">
                {copy.revenueTrend}
              </p>
              <div className="mt-2">
                <Bars
                  values={data.series.map((p) => p.revenue)}
                  labels={data.series.map((p) => p.date.slice(5))}
                  ariaLabel={copy.revenueTrend}
                />
              </div>
            </section>
            <section className="rounded-[8px] border border-ink/[0.06] bg-white p-3.5 dark:border-fog/[0.07] dark:bg-ink">
              <p className="text-[11px] font-bold uppercase tracking-[0.1em] text-ink/65 dark:text-fog/65">
                {copy.peakHours}
              </p>
              <div className="mt-2">
                <Bars
                  values={data.peak_hours}
                  labels={hourLabels}
                  tone="bg-emerald-500"
                  ariaLabel={copy.peakHours}
                />
              </div>
            </section>
          </div>

          <section className="rounded-[8px] border border-ink/[0.06] bg-white p-3.5 dark:border-fog/[0.07] dark:bg-ink">
            <p className="text-[11px] font-bold uppercase tracking-[0.1em] text-ink/65 dark:text-fog/65">
              {copy.topItems}
            </p>
            <ul className="mt-2 space-y-1.5">
              {data.top_items.map((item, index) => {
                const max = Math.max(1, ...data.top_items.map((i) => i.quantity));
                return (
                  <li key={item.name} className="flex items-center gap-2 text-[12px]">
                    <span className="w-4 shrink-0 tabular-nums text-ink/65 dark:text-fog/65">{index + 1}</span>
                    <span className="min-w-0 flex-1">
                      <span className="flex items-baseline justify-between gap-2">
                        <span className="truncate font-semibold text-ink dark:text-fog">{item.name}</span>
                        <span className="shrink-0 tabular-nums text-ink/65 dark:text-fog/65">
                          {copy.qty.replace("{n}", String(item.quantity))} · {money(item.revenue)}
                        </span>
                      </span>
                      <span className="mt-1 block h-1.5 overflow-hidden rounded-full bg-ink/[0.06] dark:bg-fog/[0.08]">
                        <span className="block h-full rounded-full bg-deep-violet" style={{ width: `${(item.quantity / max) * 100}%` }} />
                      </span>
                    </span>
                  </li>
                );
              })}
            </ul>
          </section>
        </>
      ) : (
        <div className="rounded-[8px] border border-dashed border-[var(--ui-line-strong)] px-4 py-6 text-center">
          <p className="text-[12.5px] font-semibold text-[var(--ui-text)]">{copy.noOrders}</p>
          <p className="mt-1 text-[11px] text-[var(--ui-ink-2)]">{copy.emptyHint}</p>
        </div>
      )}
    </div>
  );
}
