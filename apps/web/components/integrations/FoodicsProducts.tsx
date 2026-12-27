"use client";

import { useEffect, useState } from "react";

import { apiFetch } from "@/lib/api-rag";
import PlanRequiredCard from "@/components/billing/PlanRequiredCard";
import { isEntitlementError } from "@/lib/entitlements";
import { useI18n } from "@/lib/i18n/I18nProvider";

/**
 * Synced Foodics products: what the Menu Mirror put in our catalog.
 *
 * Reads our own mirror (never Foodics), so the list works offline and stays
 * fast. Search is server-side (bounded), stock is what Foodics last said.
 */

interface Product {
  foodics_product_id: string;
  name: string;
  category: string | null;
  price: number | null;
  currency: string | null;
  in_stock: boolean;
  active: boolean;
  updated_at: string | null;
}

const COPY = {
  en: {
    title: "Products",
    sub: "Everything synced from your Foodics menu - prices and availability as Foodics last reported them.",
    search: "Search products…",
    empty: "No products synced yet. They appear after the first Foodics menu sync.",
    noMatch: "No product matches that search.",
    soldOut: "Sold out",
    inStock: "Available",
    hidden: "Hidden",
    loadFail: "Could not load the products.",
    retry: "Retry",
    price: "Price",
  },
  ar: {
    title: "المنتجات",
    sub: "كل ما تمت مزامنته من قائمة Foodics — الأسعار والتوفر كما أبلغت Foodics آخر مرة.",
    search: "ابحث في المنتجات…",
    empty: "لا منتجات متزامنة بعد. تظهر بعد أول مزامنة لقائمة Foodics.",
    noMatch: "لا منتج يطابق البحث.",
    soldOut: "غير متوفر",
    inStock: "متوفر",
    hidden: "مخفي",
    loadFail: "تعذّر تحميل المنتجات.",
    retry: "إعادة المحاولة",
    price: "السعر",
  },
};

export default function FoodicsProducts() {
  const { locale } = useI18n();
  const copy = COPY[locale === "ar" ? "ar" : "en"];
  const [items, setItems] = useState<Product[] | null>(null);
  const [query, setQuery] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [lockedFeature, setLockedFeature] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    // Debounced server search: one bounded request, never a full-table pull.
    const timer = window.setTimeout(() => {
      apiFetch(
        `/api/v1/integrations/foodics/products?search=${encodeURIComponent(query.trim())}`,
      ).then(
        (data) => {
          if (!cancelled) {
            setItems(((data as { items?: Product[] }).items ?? []) as Product[]);
            setError(null);
          }
        },
        (e: unknown) => {
          if (!cancelled) {
            if (isEntitlementError(e)) {
              setLockedFeature(e.feature ?? "integrations_api");
            } else {
              setItems([]);
              setError(e instanceof Error ? e.message : copy.loadFail);
            }
          }
        },
      );
    }, 250);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [query, copy.loadFail]);

  if (lockedFeature) {
    return <PlanRequiredCard feature={lockedFeature} />;
  }

  const money = (product: Product) =>
    product.price === null
      ? "—"
      : `${new Intl.NumberFormat("en-US", { maximumFractionDigits: 2 }).format(product.price)}${product.currency ? ` ${product.currency}` : ""}`;

  return (
    <section className="rounded-[8px] border border-ink/[0.06] bg-white p-4 dark:border-fog/[0.07] dark:bg-ink sm:p-5">
      <h2 className="text-[15px] font-semibold text-[var(--ui-text)]">{copy.title}</h2>
      <p className="mt-0.5 text-[11.5px] text-[var(--ui-ink-2)]">{copy.sub}</p>

      <input
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        placeholder={copy.search}
        aria-label={copy.search}
        className="mt-3 h-9 w-full max-w-xs rounded-[8px] border border-ink/10 bg-white px-3 text-[12.5px] text-ink outline-none focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-ink/20 dark:border-fog/10 dark:bg-ink dark:text-fog"
      />

      {error && (
        <p role="alert" className="mt-3 rounded-[8px] bg-red-50 px-3 py-2 text-[12px] font-semibold text-red-700 ring-1 ring-red-200">
          {error}
        </p>
      )}

      {items === null ? (
        <div className="mt-4 space-y-2" aria-hidden>
          {[0, 1, 2].map((i) => (
            <div key={i} className="h-10 animate-pulse rounded-[8px] bg-[var(--ui-sunken)]" />
          ))}
        </div>
      ) : items.length === 0 ? (
        <p className="mt-4 rounded-[8px] bg-ink/[0.03] px-3 py-4 text-center text-[12px] text-ink/65 dark:bg-fog/[0.05] dark:text-fog/65">
          {query.trim() ? copy.noMatch : copy.empty}
        </p>
      ) : (
        <ul className="mt-3 divide-y divide-ink/[0.06] dark:divide-fog/[0.08]">
          {items.map((product) => (
            <li key={product.foodics_product_id} className="flex flex-wrap items-center gap-2 py-2.5">
              <span className="min-w-[8rem] flex-1">
                <span className="block truncate text-[12.5px] font-semibold text-ink dark:text-fog">
                  {product.name}
                </span>
                {product.category && (
                  <span className="block truncate text-[10.5px] uppercase tracking-wide text-ink/65 dark:text-fog/65">
                    {product.category}
                  </span>
                )}
              </span>
              <span className="shrink-0 text-[12px] font-semibold tabular-nums text-ink/70 dark:text-fog/70">
                {money(product)}
              </span>
              <span
                className={`shrink-0 rounded-full px-2 py-0.5 text-[9.5px] font-bold uppercase tracking-wide ${
                  product.in_stock
                    ? "bg-emerald-500/10 text-emerald-600"
                    : "bg-amber-500/10 text-amber-700 dark:text-amber-400"
                }`}
              >
                {product.in_stock ? copy.inStock : copy.soldOut}
              </span>
              {!product.active && (
                <span className="shrink-0 rounded-full bg-ink/[0.05] px-2 py-0.5 text-[9.5px] font-bold uppercase tracking-wide text-ink/65 dark:bg-fog/[0.06] dark:text-fog/65">
                  {copy.hidden}
                </span>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
