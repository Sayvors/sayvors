"use client";

import Link from "next/link";
import PlanUnlockCat from "@/components/billing/PlanUnlockCat";
import { featureLabelFor } from "@/lib/feature-labels";
import { useI18n } from "@/lib/i18n/I18nProvider";
import { isPilotFeature } from "@/lib/pilot-pricing";

/**
 * Inline plan gate for a card/panel whose data comes from a plan-gated
 * endpoint. Replaces "Could not load ... Retry" errors with an upgrade CTA
 * when the API denied access because of the tenant's plan.
 */
export default function PlanRequiredCard({
  feature,
  compact = false,
  className = "",
}: {
  feature: string | null;
  compact?: boolean;
  className?: string;
}) {
  const { t, locale } = useI18n();
  const plans = t.dashboard.plans;
  const label = feature ? featureLabelFor(feature, locale) : "";
  const title = label
    ? plans.planGateTitleFallback.replace("{feature}", label)
    : plans.premiumTitle;
  const body = label
    ? plans.planGateBodyFallback.replace("{feature}", label)
    : plans.premiumBody.replace("{feature}", plans.premiumTitle);

  // Pilot features are not for sale yet: label them "In pilot" instead of
  // showing a plan-unlock cat and an upgrade button.
  if (isPilotFeature(feature)) {
    return (
      <div
        role="status"
        data-plan-required={feature ?? "plan"}
        data-pilot-feature="true"
        className={`flex flex-col items-center justify-center gap-1.5 rounded-[8px] border border-ink/[0.08] bg-ink/[0.03] text-center text-ink dark:border-fog/[0.1] dark:bg-fog/[0.05] dark:text-fog ${
          compact ? "px-3 py-4" : "px-4 py-5"
        } ${className}`}
      >
        <span className="inline-flex shrink-0 rounded-full bg-amber-100 px-2 py-0.5 text-[9px] font-bold uppercase tracking-wide text-amber-800 dark:bg-amber-900/30 dark:text-amber-300">
          {plans.inPilot}
        </span>
        <p className="text-[12px] font-bold leading-snug">{label}</p>
        <p className="text-[11px] leading-relaxed text-ink/60 dark:text-fog/60">
          {plans.pilotFeatureNote}
        </p>
      </div>
    );
  }

  return (
    <div
      role="status"
      data-plan-required={feature ?? "plan"}
      className={`flex flex-col items-center gap-3 rounded-[8px] border border-ink/[0.08] bg-ink/[0.03] text-center text-ink dark:border-fog/[0.1] dark:bg-fog/[0.05] dark:text-fog ${
        compact ? "px-3 py-4" : "px-4 py-5"
      } ${className}`}
    >
      <PlanUnlockCat size={compact ? "md" : "lg"} />
      <div className="min-w-0">
        <p className="text-[12px] font-bold leading-snug">{title}</p>
        <p className="mt-0.5 text-[11px] leading-relaxed text-ink/60 dark:text-fog/60">
          {body}
        </p>
      </div>
      <Link
        href="/dashboard/plans"
        className="shrink-0 rounded-[8px] bg-deep-violet px-3 py-1.5 text-[11px] font-bold text-white transition hover:bg-deep-violet/90 active:translate-y-[2px] active:scale-[0.98] focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-deep-violet"
      >
        {plans.updatePlan}
      </Link>
    </div>
  );
}
