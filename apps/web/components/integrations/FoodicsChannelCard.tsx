"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { apiFetch } from "@/lib/api-rag";
import PlanRequiredCard from "@/components/billing/PlanRequiredCard";
import { isEntitlementError } from "@/lib/entitlements";
import { useI18n } from "@/lib/i18n/I18nProvider";

/**
 * The Foodics row on the Channels page.
 *
 * Same shape as the messaging channels: one card, its live state, and a
 * click into its own hub page for connection and settings. It never connects
 * from here - the hub owns the OAuth flow.
 */

interface Connection {
  id: string;
  business_name: string | null;
  status: string;
}

const COPY = {
  en: {
    title: "POS & tools",
    sub: "Connect the systems your business already runs on.",
    foodics: "Foodics POS",
    body: "Menu, branches, customers and orders for the assistant.",
    connected: "Connected",
    needsReauth: "Reconnect needed",
    notConnected: "Not connected",
    open: "Open",
  },
  ar: {
    title: "نقاط البيع والأدوات",
    sub: "اربط الأنظمة التي يدير بها نشاطك عمله.",
    foodics: "Foodics POS",
    body: "القائمة والفروع والعملاء والطلبات للمساعد.",
    connected: "متصل",
    needsReauth: "يحتاج إعادة ربط",
    notConnected: "غير متصل",
    open: "فتح",
  },
};

export default function FoodicsChannelCard() {
  const { locale } = useI18n();
  const copy = COPY[locale === "ar" ? "ar" : "en"];
  // Q8: Foodics is a pilot integration, not a live connection by default.
  // Keep the card hidden unless the deployment explicitly enables it; the
  // pilot deep link (/settings?tab=connections&channel=foodics) still works.
  const enabled = process.env.NEXT_PUBLIC_FOODICS_CONNECT_ENABLED === "true";
  if (!enabled) return null;
  // undefined = still loading, null = no connection
  const [connection, setConnection] = useState<Connection | null | undefined>(undefined);
  const [lockedFeature, setLockedFeature] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    apiFetch("/api/v1/integrations/foodics").then(
      (rows) => {
        if (!cancelled) setConnection((rows as Connection[])[0] ?? null);
      },
      (e: unknown) => {
        if (cancelled) return;
        if (isEntitlementError(e)) {
          setLockedFeature(e.feature ?? "integrations_api");
          setConnection(null);
        } else {
          // A failed read must not hide the row: show it as not connected.
          setConnection(null);
        }
      },
    );
    return () => {
      cancelled = true;
    };
  }, []);

  const status =
    connection === undefined
      ? "…"
      : connection === null
        ? copy.notConnected
        : connection.status === "active"
          ? copy.connected
          : copy.needsReauth;
  const live = connection?.status === "active";

  return (
    <section className="space-y-3">
      <div>
        <h2 className="text-[15px] font-semibold text-ink dark:text-fog">{copy.title}</h2>
        <p className="text-[11px] text-ink/65 dark:text-fog/65">{copy.sub}</p>
      </div>

      {lockedFeature ? (
        <PlanRequiredCard feature={lockedFeature} compact />
      ) : (
      <Link
        href="/dashboard/settings?tab=connections&channel=foodics&view=settings"
        className="flex items-center gap-3 rounded-[8px] border border-ink/[0.06] bg-white p-4 transition hover:border-deep-violet/30 hover:bg-ink/[0.02] focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-[var(--ui-ink)] dark:border-fog/[0.06] dark:bg-ink dark:hover:bg-fog/[0.04]"
      >
        <span
          aria-hidden
          className="flex h-10 w-10 shrink-0 items-center justify-center rounded-[8px] bg-[#EF4B24]/10 text-[15px] font-black text-[#EF4B24]"
        >
          F
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-[13.5px] font-semibold text-ink dark:text-fog">
            {copy.foodics}
          </span>
          <span className="block truncate text-[11.5px] text-ink/65 dark:text-fog/65">
            {connection?.business_name || copy.body}
          </span>
        </span>
        <span
          className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide ${
            live
              ? "bg-emerald-500/10 text-emerald-600"
              : "bg-ink/[0.05] text-ink/65 dark:bg-fog/[0.06] dark:text-fog/65"
          }`}
        >
          {status}
        </span>
        <span aria-hidden className="shrink-0 text-ink/65 dark:text-fog/65">
          →
        </span>
      </Link>
      )}
    </section>
  );
}
