"use client";

import { Fragment, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { queryKeys } from "@/lib/query-keys";
import LogoLoader from "@/components/LogoLoader";
import {
  createBillingRequest,
  getBudget,
  getEntitlements,
  getPlans,
  type Budget,
  type Entitlements as EntitlementsType,
  type WebPlan,
} from "@/lib/api-billing";
import { apiFetch } from "@/lib/api-rag";

interface ApiChannel {
  id: string;
  status: string;
}

import { FEATURE_LABELS, FEATURE_LABELS_AR, FEATURE_ORDER } from "@/lib/feature-labels";
import { useI18n } from "@/lib/i18n/I18nProvider";
import { planLabel } from "@/lib/plan-gating";
import { HIDE_PRICING, PILOT_FEATURES } from "@/lib/pilot-pricing";

// Indexes into each plan's hardcoded highlights (below). Keep in sync when
// highlight order changes. Pilot = not sold as ready; tagged "In pilot" in UI.
const PILOT_HIGHLIGHT_INDEXES: Record<string, number[]> = {
  core: [3, 4],
  growth: [1, 2],
  enterprise: [2, 3],
};

function fmtCents(c: number, locale: string): string {
  const n = new Intl.NumberFormat(locale === "ar" ? "ar-SA-u-nu-latn" : "en-US", {
    maximumFractionDigits: 0,
  }).format(c / 100);
  return `$${n}`;
}

function fmtNum(n: number, locale: string): string {
  return new Intl.NumberFormat(locale === "ar" ? "ar-SA-u-nu-latn" : "en-US", {
    maximumFractionDigits: 0,
  }).format(n);
}

// Curated presentation for the public Core / Growth / Enterprise catalog.
// The API is the source of truth for prices, limits and feature flags; this
// copy only explains what each tier is for. Unknown public plans fall back to
// the API description + feature labels so admin-created plans still render.
const PLAN_PRESENTATION: Record<
  "en" | "ar",
  Record<string, { tagline: string; branches: string; highlights: string[] }>
> = {
  en: {
    core: {
      tagline: "Control every branch",
      branches: "From 3 branches",
      highlights: [
        "Branch data, hours and reviews in one place",
        "Dialect replies with your approval rules",
        "Tickets, alerts and today brief",
        "Reports",
        "Benchmarking included",
        "Employee mentions included",
        "Posts & media, team roles, location setup, Google updates, Memory, Ask Sayvors, Data Bank and MCP",
      ],
    },
    growth: {
      tagline: "Run every channel, every day",
      branches: "From 5 branches",
      highlights: [
        "Everything in Core",
        "WhatsApp and social inbox with leads",
        "Review requests after order or payment",
        "Guard alerts, including photos showing a foreign contact number",
      ],
    },
    enterprise: {
      tagline: "Protect the whole brand",
      branches: "From 20 branches",
      highlights: [
        "Everything in Growth",
        "Full Brand Protection: fake branches, scans and evidence",
        "Advanced integrations",
        "API",
        "Success manager and support agreement",
      ],
    },
  },
  ar: {
    core: {
      tagline: "تحكّم في كل فرع",
      branches: "من 3 فروع",
      highlights: [
        "بيانات الفروع وساعات العمل والتقييمات في مكان واحد",
        "ردود بلهجة المقيّم مع قواعد الموافقة الخاصة بك",
        "التذاكر والتنبيهات وملخص اليوم",
        "التقارير",
        "المقارنة المعيارية مشمولة",
        "ذكر الموظفين مشمول",
        "المنشورات والوسائط والفرق والمواقع وتحديثات Google والذاكرة وAsk Sayvors وبنك البيانات وMCP",
      ],
    },
    growth: {
      tagline: "شغّل كل قناة، كل يوم",
      branches: "من 5 فروع",
      highlights: [
        "كل ما في باقة Core",
        "صندوق واتساب والتواصل الاجتماعي مع العملاء المحتملين",
        "طلبات التقييم بعد الطلب أو الدفع",
        "تنبيهات الحارس، بما فيها الصور التي تحمل رقم تواصل أجنبياً",
      ],
    },
    enterprise: {
      tagline: "احمِ العلامة التجارية بالكامل",
      branches: "من 20 فرعاً",
      highlights: [
        "كل ما في باقة Growth",
        "حماية النشاط الكاملة: الفروع المزيفة والفحوصات والأدلة",
        "تكاملات متقدمة",
        "واجهة API",
        "مدير نجاح واتفاقية دعم",
      ],
    },
  },
};

const FEATURE_GROUPS: { en: string; ar: string; keys: string[] }[] = [
  {
    en: "Branch operations",
    ar: "إدارة الفروع",
    keys: ["channels", "posts", "media", "scheduling", "verifications", "bulk_edit_csv", "reviews", "growth", "analytics"],
  },
  {
    en: "AI & knowledge",
    ar: "الذكاء والمعرفة",
    keys: ["ai_replies", "assistant", "automation", "databank", "social_response_style"],
  },
  {
    en: "Team & insight",
    ar: "الفريق والرؤى",
    keys: ["employee_mentions", "reports", "ticket_assignment", "benchmarking", "benchmark_external", "leads"],
  },
  {
    en: "Messaging & growth",
    ar: "التواصل والنمو",
    keys: ["messaging", "social_inbox", "review_requests"],
  },
  {
    en: "Protection & Enterprise",
    ar: "الحماية والمؤسسات",
    keys: ["guard", "brand_protection", "integrations_api"],
  },
];

function PlanCard({
  plan,
  current,
  onSelect,
  scPerUsd,
  selectBusy,
  selectNotice,
  selectError,
}: {
  plan: WebPlan;
  current: boolean;
  onSelect: () => void;
  scPerUsd: number;
  selectBusy: boolean;
  selectNotice: string | null;
  selectError: string | null;
}) {
  const { t, locale } = useI18n();
  const labels = locale === "ar" ? FEATURE_LABELS_AR : FEATURE_LABELS;
  const presentation =
    PLAN_PRESENTATION[locale === "ar" ? "ar" : "en"][plan.slug] ?? null;
  const enabledFeatures = FEATURE_ORDER.filter((k) => (plan.features || {})[k]);
  const fallbackHighlights = enabledFeatures.slice(0, 8).map((k) => labels[k] || k);
  const highlights = presentation?.highlights ?? fallbackHighlights;
  const isEnterprise = plan.slug === "enterprise";
  const creditCents = plan.included_credit_cents;
  return (
    <div
      className={`relative flex flex-col rounded-[8px] border border-ink/[0.08] bg-white p-6 ${
        current ? "ring-2 ring-emerald-400/60" : ""
      }`}
    >
      {current && (
        <div className="absolute -top-3 right-4 rounded-full bg-deep-violet px-3 py-1 text-[10px] font-bold uppercase tracking-wider text-white shadow-lg">
          {t.dashboard.plans.currentBadge}
        </div>
      )}

      <div className="mb-4">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="text-[20px] font-bold tracking-tight text-ink dark:text-fog">
            {planLabel(plan.slug, t.dashboard.plans.planNames, plan.name)}
          </h3>
          <span className="rounded-full bg-deep-violet/10 px-2.5 py-0.5 text-[10px] font-bold uppercase tracking-wide text-deep-violet dark:bg-deep-violet/20 dark:text-violet-soft">
            {presentation?.branches ??
              (plan.max_locations == null
                ? t.dashboard.plans.unlimited
                : `${fmtNum(plan.max_locations, locale)} ${t.dashboard.plans.locations.toLowerCase()}`)}
          </span>
        </div>
        <p className="mt-1.5 text-[13px] font-semibold text-ink/75 dark:text-fog/75">
          {presentation?.tagline ?? plan.description}
        </p>
        {presentation?.tagline && plan.description && (
          <p className="mt-0.5 text-[11.5px] text-ink/65 dark:text-fog/65">{plan.description}</p>
        )}
      </div>

      {!HIDE_PRICING && (
        <div className="mb-5 flex items-baseline gap-1">
          <span className="text-[34px] font-extrabold tracking-tight text-ink dark:text-fog">
            {isEnterprise ? t.dashboard.plans.custom : plan.price_cents === 0 ? t.dashboard.plans.free : fmtCents(plan.price_cents, locale)}
          </span>
          {!isEnterprise && plan.price_cents > 0 && (
            <span className="text-[13px] text-ink/65 dark:text-fog/65">{t.dashboard.plans.perMonth}</span>
          )}
        </div>
      )}

      <div className="mb-5 grid grid-cols-2 gap-2 text-[11px]">
        {!HIDE_PRICING && (
          <div className="rounded-[8px] bg-ink/[0.03] px-3 py-2 dark:bg-fog/[0.04]">
            <div className="text-ink/65 dark:text-fog/65">{t.dashboard.plans.aiCredit}</div>
            <div className="font-semibold text-ink dark:text-fog">
              {isEnterprise
                ? t.dashboard.plans.custom
                : `${fmtNum(Math.round((creditCents / 100) * scPerUsd), locale)} SC`}
            </div>
          </div>
        )}
        <div className={`rounded-[8px] bg-ink/[0.03] px-3 py-2 dark:bg-fog/[0.04] ${HIDE_PRICING ? "col-span-2" : ""}`}>
          <div className="text-ink/65 dark:text-fog/65">{t.dashboard.plans.channels}</div>
          <div className="font-semibold text-ink dark:text-fog">
            {isEnterprise ? t.dashboard.plans.custom : plan.max_channels == null ? t.dashboard.plans.unlimited : plan.max_channels}
          </div>
        </div>
        <div className="col-span-2 rounded-[8px] bg-ink/[0.03] px-3 py-2 dark:bg-fog/[0.04]">
          <div className="text-ink/65 dark:text-fog/65">{t.dashboard.plans.whatsappMonthly}</div>
          <div className="font-semibold text-ink dark:text-fog">
            {isEnterprise
              ? t.dashboard.plans.custom
              : plan.max_messages_per_month == null
                ? t.dashboard.plans.unlimited
                : fmtNum(plan.max_messages_per_month, locale)}
          </div>
        </div>
        <div className="col-span-2 rounded-[8px] bg-ink/[0.03] px-3 py-2 dark:bg-fog/[0.04]">
          <div className="text-ink/65 dark:text-fog/65">{t.dashboard.plans.locations}</div>
          <div className="font-semibold text-ink dark:text-fog">
            {isEnterprise
              ? t.dashboard.plans.custom
              : plan.max_locations == null
                ? t.dashboard.plans.unlimited
                : fmtNum(plan.max_locations, locale)}
          </div>
        </div>
        <div className="col-span-2 rounded-[8px] bg-ink/[0.03] px-3 py-2 dark:bg-fog/[0.04]">
          <div className="text-ink/65 dark:text-fog/65">{t.dashboard.plans.teamMembers}</div>
          <div className="font-semibold text-ink dark:text-fog">
            {isEnterprise
              ? t.dashboard.plans.custom
              : plan.max_team_members == null
                ? t.dashboard.plans.unlimited
                : fmtNum(plan.max_team_members, locale)}
          </div>
        </div>
        <div className="col-span-2 rounded-[8px] bg-ink/[0.03] px-3 py-2 dark:bg-fog/[0.04]">
          <div className="text-ink/65 dark:text-fog/65">{t.dashboard.plans.regenerations}</div>
          <div className="font-semibold text-ink dark:text-fog">
            {isEnterprise
              ? t.dashboard.plans.custom
              : plan.max_regenerations_day == null
                ? t.dashboard.plans.unlimited
                : fmtNum(plan.max_regenerations_day, locale)}
          </div>
        </div>
      </div>

      <ul className="mb-6 flex-1 space-y-2.5">
        {highlights.map((line, index) => (
          <li key={index} className="flex items-start gap-2.5 text-[12px] leading-relaxed text-ink/75 dark:text-fog/75">
            <span className="mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-emerald-500/15 text-emerald-600 dark:text-emerald-400">
              <svg viewBox="0 0 12 12" className="h-2.5 w-2.5" fill="none" stroke="currentColor" strokeWidth="2.5">
                <path d="M2.5 6l2.5 2.5L9.5 3.5" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </span>
            <span>
              {line}
              {(PILOT_HIGHLIGHT_INDEXES[plan.slug] ?? []).includes(index) && (
                <span className="ms-1.5 inline-flex shrink-0 rounded-full bg-amber-100 px-1.5 py-0.5 align-middle text-[9px] font-bold uppercase tracking-wide text-amber-800 dark:bg-amber-900/30 dark:text-amber-300">
                  {t.dashboard.plans.inPilot}
                </span>
              )}
            </span>
          </li>
        ))}
        {!presentation && enabledFeatures.length > fallbackHighlights.length && (
          <li className="text-[11px] text-ink/65 dark:text-fog/65">
            +{enabledFeatures.length - fallbackHighlights.length} {t.dashboard.plans.feature.toLowerCase()}
          </li>
        )}
      </ul>

      <button
        onClick={onSelect}
        disabled={current || selectBusy}
        className={`w-full rounded-[8px] px-4 py-3 text-[13px] font-bold transition-all ${
          current
            ? "cursor-default bg-emerald-500/10 text-emerald-600 dark:text-emerald-400"
            : "bg-deep-violet text-white hover:bg-deep-violet/90 active:scale-[0.98] disabled:opacity-50"
        }`}
      >
        {current
          ? t.dashboard.plans.currentPlanCta
          : selectBusy
            ? t.dashboard.billing.topup.sending
            : t.dashboard.plans.request}
      </button>
      {(selectNotice || selectError) && (
        <p
          role="status"
          className={`mt-2 text-[11px] leading-snug ${
            selectError ? "text-red-600" : "text-emerald-600 dark:text-emerald-400"
          }`}
        >
          {selectError ?? selectNotice}
        </p>
      )}
    </div>
  );
}

export default function PlansPage() {
  const { t, locale } = useI18n();
  const queryClient = useQueryClient();
  const [requestBusy, setRequestBusy] = useState(false);
  const [requestSlug, setRequestSlug] = useState<string | null>(null);
  const [requestNotice, setRequestNotice] = useState<string | null>(null);
  const [requestError, setRequestError] = useState<string | null>(null);
  const { data: plans, isLoading: plansLoading } = useQuery({
    queryKey: queryKeys.billing.plans(),
    queryFn: getPlans,
  });
  const { data: entitlements } = useQuery({
    queryKey: queryKeys.billing.entitlements(),
    queryFn: getEntitlements,
  });
  const { data: budget } = useQuery({
    queryKey: queryKeys.billing.budget(),
    queryFn: getBudget,
  });
  const { data: channels } = useQuery({
    queryKey: ["channels", "list", 100],
    queryFn: () => apiFetch("/api/v1/channels?limit=100") as Promise<{ items?: ApiChannel[]; total?: number }>,
  });

  const currentSlug = entitlements?.plan_slug;
  const channelCount = channels?.items?.length ?? channels?.total ?? 0;
  const maxChannels = entitlements?.max_channels ?? null;

  const handleSelect = async (plan: WebPlan) => {
    setRequestBusy(true);
    setRequestSlug(plan.slug);
    setRequestNotice(null);
    setRequestError(null);
    try {
      const result = await createBillingRequest({ kind: "plan", plan_slug: plan.slug });
      setRequestNotice(result.duplicate ? t.dashboard.billing.topup.duplicate : t.dashboard.billing.topup.sent);
      await queryClient.invalidateQueries({ queryKey: ["billing", "requests"] });
    } catch (e) {
      setRequestError(e instanceof Error ? e.message : t.dashboard.billing.topup.sendFailed);
    } finally {
      setRequestBusy(false);
    }
  };

  if (plansLoading) {
    return (
      <div className="flex h-full items-center justify-center">
        <LogoLoader />
      </div>
    );
  }

  const sortedPlans = [...(plans || [])].sort(
    (a, b) => a.sort_order - b.sort_order,
  );

  return (
    <div className="relative h-full overflow-y-auto">
      <div className="relative w-full px-4 py-4 sm:px-6 sm:py-6">
        {/* header */}
        <div className="mb-8 flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
          <div>
            <div className="inline-flex items-center gap-2 rounded-full bg-deep-violet/10 px-3 py-1 text-[11px] font-semibold text-deep-violet dark:bg-deep-violet/20 dark:text-fuchsia-300">
              <span className="h-1.5 w-1.5 rounded-full bg-deep-violet animate-pulse" />
              {t.dashboard.plans.eyebrow}
            </div>
            <h1 className="mt-3 text-[30px] font-extrabold tracking-tight text-ink dark:text-fog">
              {t.dashboard.plans.title}
            </h1>
            <p className="mt-1 max-w-2xl text-[14px] text-ink/65 dark:text-fog/65">
              {t.dashboard.plans.subtitle}
            </p>
          </div>
          {entitlements && (
            <div className="rounded-[8px] border border-ink/[0.08] bg-white px-4 py-3 dark:border-fog/[0.08] dark:bg-ink/60">
              <div className="text-[10px] uppercase tracking-wider text-ink/65 dark:text-fog/65">{t.dashboard.plans.currentPlan}</div>
              <div className="mt-0.5 text-[16px] font-bold text-ink dark:text-fog">
                {planLabel(currentSlug, t.dashboard.plans.planNames, entitlements.plan_name)}
              </div>
              <div className="text-[11px] text-ink/65 dark:text-fog/65">
                {entitlements.promo_active ? t.dashboard.plans.promoActive : entitlements.status}
              </div>
            </div>
          )}
        </div>

        {/* usage strip */}
        {entitlements && (
          <div className={`mb-8 grid grid-cols-1 gap-3 ${HIDE_PRICING ? "sm:grid-cols-2" : "sm:grid-cols-3"}`}>
            <UsageMeter
              label={t.dashboard.plans.channels}
              used={channelCount}
              max={maxChannels}
              barClass="bg-sky-500"
            />
            {!HIDE_PRICING && (
              <UsageMeter
                label={t.dashboard.plans.sayvorsCredits}
                used={budget ? (budget.balance_cents / 100) * (budget.credits_per_usd ?? 1000) : 0}
                max={null}
                barClass="bg-emerald-500"
                display={
                  budget
                    ? `${fmtNum(Math.round((budget.balance_cents / 100) * (budget.credits_per_usd ?? 1000)), locale)} SC`
                    : "—"
                }
              />
            )}
            <UsageMeter
              label={t.dashboard.plans.whatsappMonthly}
              used={entitlements.messages_used_this_month}
              max={entitlements.max_messages_per_month ?? null}
              barClass="bg-amber-500"
              display={
                entitlements.max_messages_per_month == null
                  ? `${fmtNum(entitlements.messages_used_this_month, locale)} / ${t.dashboard.plans.unlimited}`
                  : `${fmtNum(entitlements.messages_used_this_month, locale)} / ${fmtNum(entitlements.max_messages_per_month, locale)}`
              }
            />
          </div>
        )}

        {!HIDE_PRICING && (
          <div className="-mt-4 mb-8 flex justify-end">
            <Link
              href="/dashboard/billing/topup"
              className="inline-flex items-center gap-1.5 rounded-[8px] border border-ink/[0.08] bg-white px-3.5 py-2 text-[12px] font-semibold text-ink/60 transition hover:border-deep-violet/30 hover:text-deep-violet dark:border-fog/[0.1] dark:bg-ink dark:text-fog/60"
            >
              {t.dashboard.plans.topup}
              <span aria-hidden>→</span>
            </Link>
          </div>
        )}

        {/* plan grid */}
        <div className={`grid grid-cols-1 gap-6 ${sortedPlans.length >= 3 ? "lg:grid-cols-3" : "md:grid-cols-2"}`}>
          {sortedPlans.map((p) => (
            <PlanCard
              key={p.id}
              plan={p}
              current={p.slug === currentSlug}
              scPerUsd={budget?.credits_per_usd ?? 1000}
              onSelect={() => void handleSelect(p)}
              selectBusy={requestBusy && requestSlug === p.slug}
              selectNotice={requestSlug === p.slug ? requestNotice : null}
              selectError={requestSlug === p.slug ? requestError : null}
            />
          ))}
        </div>

        {/* feature matrix */}
        <div className="mt-12">
          <h2 className="mb-4 text-[18px] font-bold text-ink dark:text-fog">{t.dashboard.plans.featureComparison}</h2>
          <div className="overflow-x-auto rounded-[8px] border border-ink/[0.08] bg-white dark:border-fog/[0.08] dark:bg-ink/60">
            <table className="w-full text-[12px]">
              <thead>
                <tr className="border-b border-ink/[0.06] dark:border-fog/[0.06]">
                  <th className="px-4 py-3 text-left font-semibold text-ink/60 dark:text-fog/60">{t.dashboard.plans.feature}</th>
                  {sortedPlans.map((p) => (
                    <th
                      key={p.id}
                      className={`px-3 py-3 text-center font-semibold ${
                        p.slug === currentSlug ? "text-emerald-600 dark:text-emerald-400" : "text-ink/70 dark:text-fog/70"
                      }`}
                    >
                      {planLabel(p.slug, t.dashboard.plans.planNames, p.name)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {FEATURE_GROUPS.map((group) => (
                  <Fragment key={group.en}>
                    <tr className="bg-ink/[0.02] dark:bg-fog/[0.03]">
                      <td
                        colSpan={sortedPlans.length + 1}
                        className="px-4 py-2 text-[11px] font-bold uppercase tracking-wide text-ink/65 dark:text-fog/65"
                      >
                        {locale === "ar" ? group.ar : group.en}
                      </td>
                    </tr>
                    {group.keys.map((k) => (
                      <tr key={k} className="border-b border-ink/[0.04] last:border-0 dark:border-fog/[0.04]">
                        <td className="px-4 py-2.5 text-ink/75 dark:text-fog/75">
                          {(locale === "ar" ? FEATURE_LABELS_AR : FEATURE_LABELS)[k] ?? k}
                          {PILOT_FEATURES.has(k) && (
                            <span className="ms-1.5 inline-flex shrink-0 rounded-full bg-amber-100 px-1.5 py-0.5 align-middle text-[9px] font-bold uppercase tracking-wide text-amber-800 dark:bg-amber-900/30 dark:text-amber-300">
                              {t.dashboard.plans.inPilot}
                            </span>
                          )}
                        </td>
                        {sortedPlans.map((p) => {
                          const on = !!(p.features || {})[k];
                          return (
                            <td key={p.id} className="px-3 py-2.5 text-center">
                              {on ? (
                                <span className="inline-flex h-5 w-5 items-center justify-center rounded-full bg-emerald-500/15 text-emerald-600 dark:text-emerald-400">
                                  <svg viewBox="0 0 12 12" className="h-3 w-3" fill="none" stroke="currentColor" strokeWidth="2.5">
                                    <path d="M2.5 6l2.5 2.5L9.5 3.5" strokeLinecap="round" strokeLinejoin="round" />
                                  </svg>
                                </span>
                              ) : (
                                <span className="inline-block h-1.5 w-1.5 rounded-full bg-ink/15 dark:bg-fog/15" />
                              )}
                            </td>
                          );
                        })}
                      </tr>
                    ))}
                  </Fragment>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        <p className="mt-8 text-center text-[11px] text-ink/65 dark:text-fog/65">
          {t.dashboard.plans.footer}
        </p>
      </div>
    </div>
  );
}

function UsageMeter({
  label,
  used,
  max,
  barClass,
  suffix,
  display,
}: {
  label: string;
  used: number;
  max: number | null;
  barClass: string;
  suffix?: string;
  display?: string;
}) {
  const pct = max && max > 0 ? Math.min(100, (used / max) * 100) : 0;
  return (
    <div className="rounded-[8px] border border-ink/[0.08] bg-white p-4 dark:border-fog/[0.08] dark:bg-ink/60">
      <div className="flex items-center justify-between">
        <span className="text-[11px] font-medium text-ink/65 dark:text-fog/65">{label}</span>
        <span className="text-[12px] font-bold text-ink dark:text-fog">
          {display ?? `${used}${suffix ? suffix : ""}${max != null ? ` / ${max}` : ""}`}
        </span>
      </div>
      <div className="mt-2 h-2 overflow-hidden rounded-full bg-ink/[0.06] dark:bg-fog/[0.08]">
        <div
          className={`h-full rounded-full ${barClass} transition-all duration-700`}
          style={{ width: `${max == null ? 0 : pct}%` }}
        />
      </div>
    </div>
  );
}
