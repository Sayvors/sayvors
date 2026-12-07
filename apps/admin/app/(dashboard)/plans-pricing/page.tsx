"use client";

import Link from "next/link";
import { Suspense } from "react";
import { useSearchParams } from "next/navigation";

import PlansPage from "../plans/page";
import PricingPage from "../pricing/page";

/**
 * What we charge, in one place: the plan catalog (what a tenant buys) and the
 * rate tables (what a token or a voice minute costs us). Both old pages stay
 * available at their own URLs.
 */
const TABS = [
  {
    key: "catalog",
    label: "Plan catalog",
    desc: "Plans, included credit, limits and feature flags.",
    View: PlansPage,
  },
  {
    key: "rates",
    label: "Rates",
    desc: "Token and voice prices used to meter usage.",
    View: PricingPage,
  },
] as const;

function PlansPricingContent() {
  const params = useSearchParams();
  const requested = params.get("tab") ?? "catalog";
  const activeTab = TABS.find((tab) => tab.key === requested) ?? TABS[0];
  const ActiveView = activeTab.View;

  return (
    <div className="space-y-5">
      <div className="admin-rise">
        <p className="text-[11px] font-bold uppercase tracking-[0.16em] text-ink/40">Money</p>
        <h1 className="mt-1 text-[26px] font-bold leading-none tracking-tight text-ink">Plans &amp; pricing</h1>
        <p className="mt-2 max-w-[680px] text-[13px] font-medium leading-relaxed text-ink/60">
          What a tenant buys and what each unit costs: the plan catalog on one side, the rate tables on the other.
        </p>
      </div>

      <nav
        aria-label="Plans and pricing views"
        className="admin-rise flex gap-1 overflow-x-auto border-b border-[var(--ui-line)]"
      >
        {TABS.map((tab) => {
          const isActive = tab.key === activeTab.key;
          return (
            <Link
              key={tab.key}
              href={`/plans-pricing?tab=${tab.key}`}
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

export default function PlansPricingPage() {
  return (
    <Suspense fallback={<div className="panel h-64 animate-pulse" aria-hidden />}>
      <PlansPricingContent />
    </Suspense>
  );
}
