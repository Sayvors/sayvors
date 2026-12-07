"use client";

import Link from "next/link";
import { Suspense } from "react";
import { useSearchParams } from "next/navigation";

import BillingPage from "../billing/page";
import BudgetAlarmsPage from "../budget-alarms/page";
import FinancialsPage from "../financials/page";
import RequestsPage from "../requests/page";

/**
 * Money hub: the four views an operator actually needs about revenue, as tabs
 * instead of four sidebar entries that all looked the same. The underlying
 * pages are untouched and still work standalone at their old URLs.
 */
const TABS = [
  {
    key: "wallets",
    label: "Wallets",
    desc: "What each tenant can spend right now: available, held by in-flight calls, and real debt.",
    View: BillingPage,
  },
  {
    key: "books",
    label: "Monthly books",
    desc: "The month per tenant: billed, real cost, money received, and what the admin confirmed.",
    View: FinancialsPage,
  },
  {
    key: "requests",
    label: "Requests",
    desc: "Top-up and plan-change requests waiting for an operator decision.",
    View: RequestsPage,
  },
  {
    key: "alarms",
    label: "Alarms",
    desc: "Tenants with a low credit balance or debt.",
    View: BudgetAlarmsPage,
  },
] as const;

function RevenueContent() {
  const params = useSearchParams();
  const requested = params.get("tab") ?? "wallets";
  const activeTab = TABS.find((tab) => tab.key === requested) ?? TABS[0];
  const ActiveView = activeTab.View;

  return (
    <div className="space-y-5">
      <div className="admin-rise">
        <p className="text-[11px] font-bold uppercase tracking-[0.16em] text-ink/40">Money</p>
        <h1 className="mt-1 text-[26px] font-bold leading-none tracking-tight text-ink">Revenue</h1>
        <p className="mt-2 max-w-[680px] text-[13px] font-medium leading-relaxed text-ink/60">
          What tenants hold, what the month really earned, what they asked to buy, and what needs a nudge.
        </p>
      </div>

      <nav
        aria-label="Revenue views"
        className="admin-rise flex gap-1 overflow-x-auto border-b border-[var(--ui-line)]"
      >
        {TABS.map((tab) => {
          const isActive = tab.key === activeTab.key;
          return (
            <Link
              key={tab.key}
              href={`/revenue?tab=${tab.key}`}
              scroll={false}
              aria-current={isActive ? "page" : undefined}
              className={`-mb-px shrink-0 border-b-2 px-3 py-2 text-[12px] font-bold transition ${
                isActive
                  ? "border-deep-violet text-deep-violet"
                  : "border-transparent text-ink/45 hover:text-ink"
              }`}
            >
              {tab.label}
            </Link>
          );
        })}
      </nav>

      <p className="text-[12px] leading-relaxed text-ink/45">{activeTab.desc}</p>
      <div>
        <ActiveView />
      </div>
    </div>
  );
}

export default function RevenuePage() {
  return (
    <Suspense fallback={<div className="panel h-64 animate-pulse" aria-hidden />}>
      <RevenueContent />
    </Suspense>
  );
}
