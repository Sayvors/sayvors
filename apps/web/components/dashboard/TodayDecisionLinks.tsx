"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api-rag";
import { useI18n } from "@/lib/i18n/I18nProvider";

interface Signal {
  key: "tickets" | "protection";
  label: string;
  detail: string;
  count: number;
  href: string;
}

/** Compact decision links for Today → Needs decision: overdue SLA tickets and
 *  protection/profile-change alerts. Hidden when zero or unavailable. */
export default function TodayDecisionLinks() {
  const { t, locale } = useI18n();
  // Shared TanStack cache dedupes these reads against other dashboard widgets
  // and avoids a second fetch when switching Today tabs.
  const { data: signals = [] } = useQuery({
    queryKey: ["today", "decision-links", locale],
    staleTime: 30 * 1000,
    queryFn: async (): Promise<Signal[]> => {
      const [ticketsRes, guardRes] = await Promise.allSettled([
        apiFetch("/api/v1/tickets/stats"),
        apiFetch("/api/v1/guard/locations?limit=200"),
      ]);
      const out: Signal[] = [];
      if (ticketsRes.status === "fulfilled") {
        const overdue = Number(ticketsRes.value?.overdue ?? 0);
        if (overdue > 0) {
          out.push({
            key: "tickets",
            label: t.ia.todayLinks.ticketsTitle,
            detail: t.ia.todayLinks.ticketsDetail.replace("{n}", String(overdue)),
            count: overdue,
            href: "/dashboard/customers?tab=inbox&view=tickets",
          });
        }
      }
      if (guardRes.status === "fulfilled") {
        const items = (guardRes.value?.items ?? []) as { open_changes?: number }[];
        const open = items.reduce((sum, row) => sum + Number(row.open_changes || 0), 0);
        if (open > 0) {
          out.push({
            key: "protection",
            label: t.ia.todayLinks.protectionTitle,
            detail: t.ia.todayLinks.protectionDetail.replace("{n}", String(open)),
            count: open,
            href: "/dashboard/protection?tab=branchChanges",
          });
        }
      }
      return out;
    },
  });

  if (signals.length === 0) return null;

  return (
    <section aria-label={t.ia.tabs.needsAttention} className="grid gap-3 sm:grid-cols-2">
      {signals.map((signal) => (
        <Link
          key={signal.key}
          href={signal.href}
          className="flex items-center gap-3 rounded-[12px] border border-amber-200 bg-white px-4 py-3 outline-none transition hover:border-amber-300 dark:border-amber-500/30 dark:bg-[#1d1636]"
        >
          <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-amber-100 text-[13px] font-bold tabular-nums text-amber-800 dark:bg-amber-900/40 dark:text-amber-200">
            {signal.count}
          </span>
          <span className="min-w-0 flex-1">
            <span className="block truncate text-[13px] font-bold text-ink dark:text-fog">
              {signal.label}
            </span>
            <span className="block truncate text-[11.5px] text-ink/65 dark:text-fog/65">
              {signal.detail}
            </span>
          </span>
          <span className="text-[11px] font-semibold text-deep-violet dark:text-violet-soft">
            {locale === "ar" ? "←" : "→"}
          </span>
        </Link>
      ))}
    </section>
  );
}
