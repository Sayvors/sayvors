"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Breadcrumbs from "@/components/Breadcrumbs";
import LogoLoader from "@/components/LogoLoader";
import { getProfile } from "@/lib/api-profile";
import { queryKeys } from "@/lib/query-keys";
import { useI18n } from "@/lib/i18n/I18nProvider";
import {
  addPaymentMethod,
  getBudget,
  listPaymentMethods,
  removePaymentMethod,
  setDefaultMethod,
  tokenizeCard,
  type Budget,
  type PaymentMethod,
} from "@/lib/api-billing";
import { HIDE_PRICING } from "@/lib/pilot-pricing";

const inputCls =
  "w-full rounded-[8px] border border-ink/[0.08] bg-white px-3 py-2 text-[13px] text-ink outline-none transition placeholder:text-ink/65 focus:border-deep-violet/30 disabled:opacity-50 dark:border-fog/[0.1] dark:bg-ink dark:text-fog";

function fieldInput(hasError: boolean): string {
  return hasError
    ? `${inputCls} border-red-500 focus:border-red-500`
    : inputCls;
}

function Field({ label, hint, required, error, children }: { label: string; hint?: string; required?: boolean; error?: string | null; children: React.ReactNode }) {
  return (
    <div>
      <label className="mb-1 block text-[12px] font-medium text-ink/60 dark:text-fog/60">
        {label}
        {required && <span className="ml-0.5 font-bold text-red-600">*</span>}
        {hint && <span className="ml-1.5 font-normal text-ink/65 dark:text-fog/65">{hint}</span>}
      </label>
      {children}
      {error && <p className="mt-1 text-[11px] font-medium text-red-600">{error}</p>}
    </div>
  );
}

const PLAN_SLUG_KEYS: Record<string, "trial" | "free" | "starter" | "pro" | "growth" | "enterprise"> = {
  "free-trial": "trial",
  free: "free",
  starter: "starter",
  pro: "pro",
  growth: "growth",
  enterprise: "enterprise",
};

type PlanNames = {
  trial: string;
  free: string;
  starter: string;
  pro: string;
  growth: string;
  enterprise: string;
};

function planLabel(slug: string | undefined, names: PlanNames, fallback = ""): string {
  const key = slug ? PLAN_SLUG_KEYS[slug] : undefined;
  return (key && names[key]) || fallback || slug || names.trial;
}

function fill(s: string, vars: Record<string, string | number>): string {
  return Object.entries(vars).reduce(
    (out, [k, v]) => out.replaceAll(`{${k}}`, String(v)),
    s,
  );
}

function fmtMoney(n: number, locale: string): string {
  return `$${new Intl.NumberFormat(locale === "ar" ? "ar-SA-u-nu-latn" : "en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(n)}`;
}

function fmtNum(n: number, locale: string): string {
  return new Intl.NumberFormat(locale === "ar" ? "ar-SA-u-nu-latn" : "en-US", {
    maximumFractionDigits: 0,
  }).format(n);
}

function Section({ title, subtitle, children }: { title: string; subtitle: string; children: React.ReactNode }) {
  return (
    <section className="rounded-[8px] border border-ink/[0.06] bg-white p-5 dark:border-fog/[0.06] dark:bg-ink">
      <h2 className="text-[15px] font-bold text-ink dark:text-fog">{title}</h2>
      <p className="mt-0.5 text-[12px] text-ink/65 dark:text-fog/65">{subtitle}</p>
      <div className="mt-4 space-y-4">{children}</div>
    </section>
  );
}

// ── Card brand detection (BIN ranges, runs locally in the browser) ──

function detectBrand(digits: string): string {
  if (digits.length < 2) return "unknown";
  if (/^(4576|5888|6361|6054)/.test(digits)) return "mada";
  if (/^3[47]/.test(digits)) return "amex";
  if (/^(51|52|53|54|55)/.test(digits)) return "mastercard";
  if (/^2(?:22[1-9]|2[3-9]|[3-6]\d|7[01]|720)/.test(digits)) return "mastercard";
  if (/^4/.test(digits)) return "visa";
  if (/^6(?:011|5)/.test(digits)) return "discover";
  if (/^62/.test(digits)) return "unionpay";
  return digits.length >= 6 ? "other" : "unknown";
}

function expectedCardLength(brand: string): number {
  switch (brand.toLowerCase()) {
    case "amex":
      return 15;
    case "diners":
    case "carteblanche":
      return 14;
    default:
      return 16;
  }
}

function luhnValid(digits: string): boolean {
  if (digits.length < 13 || digits.length > 19) return false;
  let sum = 0;
  let alt = false;
  for (let i = digits.length - 1; i >= 0; i--) {
    let d = Number(digits[i]);
    if (alt) {
      d *= 2;
      if (d > 9) d -= 9;
    }
    sum += d;
    alt = !alt;
  }
  return sum % 10 === 0;
}

const BRAND_GRADIENT: Record<string, string> = {
  visa: "from-[#1A1F71] to-[#3B4BD8]",
  mastercard: "from-[#EB001B] to-[#F79E1B]",
  amex: "from-[#2E77BC] to-[#5EB3E4]",
  mada: "from-[#007A53] to-[#00A651]",
  discover: "from-[#F48120] to-[#B85C00]",
  unionpay: "from-[#DE1F26] to-[#007D8A]",
  applepay: "from-[#2A2440] to-[#6D28D9]",
  other: "from-[#2A2440] to-[#6D28D9]",
  unknown: "from-[#2A2440] to-[#6D28D9]",
};

function brandGradient(brand: string): string {
  return BRAND_GRADIENT[brand.toLowerCase()] ?? BRAND_GRADIENT.other;
}

const BRAND_LABEL: Record<string, string> = {
  visa: "VISA",
  mastercard: "Mastercard",
  amex: "AMEX",
  mada: "mada",
  discover: "Discover",
  unionpay: "UnionPay",
  applepay: "Apple Pay",
};

function brandLabel(brand: string, cardFallback = "Card"): string {
  return BRAND_LABEL[brand.toLowerCase()] ?? (brand.slice(0, 8).toUpperCase() || cardFallback);
}

function formatCardGroups(digits: string): string {
  const padded = (digits + "•".repeat(16)).slice(0, 16);
  return padded.replace(/(.{4})/g, "$1 ").trim();
}

function formatExpiryInput(v: string): string {
  const d = v.replace(/[^0-9]/g, "").slice(0, 4);
  if (d.length <= 2) return d;
  return `${d.slice(0, 2)}/${d.slice(2)}`;
}

function expiryError(
  v: string,
  msg: { expiryFormat: string; monthRange: string; cardExpired: string; yearFar: string },
): string | null {
  const d = v.replace(/[^0-9]/g, "");
  if (d.length < 4) return msg.expiryFormat;
  const mm = Number(d.slice(0, 2));
  const yy = Number(d.slice(2, 4));
  if (mm < 1 || mm > 12) return msg.monthRange;
  const now = new Date();
  const lastDay = new Date(2000 + yy, mm, 0);
  if (lastDay.getTime() < now.getTime()) return msg.cardExpired;
  if (2000 + yy > now.getFullYear() + 15) return msg.yearFar;
  return null;
}

function parseExpiry(v: string): { month: number; year: number } {
  const d = v.replace(/[^0-9]/g, "");
  return { month: Number(d.slice(0, 2)), year: 2000 + Number(d.slice(2, 4)) };
}

function CardPreview({ brand, digits, holder, expiry, cardFallback, yourName, expiryPh }: { brand: string; digits: string; holder: string; expiry: string; cardFallback: string; yourName: string; expiryPh: string }) {
  return (
    <div className={`relative overflow-hidden rounded-[8px] bg-gradient-to-br p-4 text-white shadow-lg ${brandGradient(brand)}`}>
      <div className="pointer-events-none absolute -right-10 -top-10 h-36 w-36 rounded-full bg-white/10" aria-hidden />
      <div className="pointer-events-none absolute -bottom-14 -left-6 h-40 w-40 rounded-full bg-black/10" aria-hidden />
      <div className="relative flex items-start justify-between">
        <div className="flex h-8 w-11 items-center justify-center rounded-[8px] bg-white/25" aria-hidden>
          <div className="h-4 w-6 rounded-[8px] border border-white/50" />
        </div>
        <span className="text-[15px] font-black tracking-wide">{brandLabel(brand, cardFallback)}</span>
      </div>
      <p className="relative mt-4 text-[16px] font-semibold tabular-nums tracking-[0.08em]">
        {formatCardGroups(digits)}
      </p>
      <div className="relative mt-3 flex items-end justify-between gap-2">
        <p className="truncate text-[11px] font-medium uppercase tracking-wide text-white/85">
          {holder.trim() || yourName}
        </p>
        <p className="shrink-0 text-[11px] font-semibold tabular-nums text-white/85">
          {expiry.replace(/[^0-9/]/g, "") || expiryPh}
        </p>
      </div>
    </div>
  );
}

export default function BillingPage() {
  const { t, locale } = useI18n();
  const b = t.dashboard.billing;
  // Payments/top-ups are hidden until the payment flow is ready. Keep the code; flip this on when supported.
  const PAYMENTS_ENABLED = false;
  const queryClient = useQueryClient();
  // Server state: one cache entry per resource. Local state below holds only
  // the card form draft and per-action busy flags.
  const accountQuery = useQuery({
    queryKey: queryKeys.billing.account(),
    queryFn: () => getProfile().catch(() => null),
  });
  const paymentMethodsQuery = useQuery({
    queryKey: queryKeys.billing.paymentMethods(),
    queryFn: listPaymentMethods,
    enabled: PAYMENTS_ENABLED,
  });
  const budgetQuery = useQuery({
    queryKey: queryKeys.billing.budget(),
    queryFn: () => getBudget().catch(() => null as Budget | null),
  });

  const budget = budgetQuery.data ?? null;
  const plan = budget?.plan ?? accountQuery.data?.plan ?? "free";
  const methods = useMemo(
    () => (Array.isArray(paymentMethodsQuery.data) ? paymentMethodsQuery.data : []),
    [paymentMethodsQuery.data],
  );
  const loading =
    accountQuery.isPending || (PAYMENTS_ENABLED && paymentMethodsQuery.isPending) || budgetQuery.isPending;

  const [busy, setBusy] = useState<string | null>(null);
  const [banner, setBanner] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);

  // Add-card form (full PAN never leaves the browser — only last4 is saved)
  const [cardNumber, setCardNumber] = useState("");
  const [expiry, setExpiry] = useState("");
  const [holder, setHolder] = useState("");
  const [makeDefault, setMakeDefault] = useState(false);
  const [cardTouched, setCardTouched] = useState(false);
  const [showAddCard, setShowAddCard] = useState(false);

  const digits = cardNumber.replace(/[^0-9]/g, "");
  const detected = detectBrand(digits);

  const numberError: string | null =
    digits.length === 0
      ? null
      : digits.length < 13
        ? fill(b.tooShort, { count: digits.length })
        : detected !== "unknown" && detected !== "other" && digits.length !== expectedCardLength(detected)
          ? fill(b.cardDigits, { brand: brandLabel(detected, b.cardFallback), len: expectedCardLength(detected), count: digits.length })
          : !luhnValid(digits)
            ? b.checksum
            : null;
  const expiryErr = expiry ? expiryError(expiry, b) : null;
  const holderError: string | null =
    holder === "" ? null : holder.trim().length < 2 ? b.holderRequired : null;

  const addCardMutation = useMutation({
    mutationFn: async (input: {
      brand: string;
      last4: string;
      month: number;
      year: number;
      holder: string | undefined;
      makeDefault: boolean;
    }) => {
      // 1) Tokenize through the gateway API (stub until real keys land).
      const tok = await tokenizeCard({
        brand: input.brand,
        last4: input.last4,
        exp_month: input.month,
        exp_year: input.year,
        holder_name: input.holder,
      });
      // 2) Save the card-on-file record with the gateway token.
      return addPaymentMethod({
        brand: input.brand,
        last4: input.last4,
        exp_month: input.month,
        exp_year: input.year,
        holder_name: input.holder,
        is_default: input.makeDefault || methods.length === 0,
        provider: tok.provider,
        provider_token: tok.token,
      });
    },
    onSuccess: (created) => {
      queryClient.setQueryData<PaymentMethod[]>(
        queryKeys.billing.paymentMethods(),
        (prev = []) => {
          const next = [created, ...prev.filter((m) => m.id !== created.id)];
          return created.is_default
            ? next.map((m) => (m.id === created.id ? m : { ...m, is_default: false }))
            : next;
        },
      );
      setCardNumber("");
      setExpiry("");
      setHolder("");
      setMakeDefault(false);
      setCardTouched(false);
      setShowAddCard(false);
      setBanner({ kind: "ok", text: b.cardSaved });
    },
    onError: (e) => {
      setBanner({
        kind: "err",
        text: e instanceof Error ? e.message.slice(0, 200) : b.cardFailed,
      });
    },
    onSettled: () => setBusy(null),
  });

  const setDefaultMutation = useMutation({
    mutationFn: setDefaultMethod,
    onSuccess: (updated) => {
      queryClient.setQueryData<PaymentMethod[]>(
        queryKeys.billing.paymentMethods(),
        (prev = []) =>
          prev.map((m) =>
            m.id === updated.id ? updated : { ...m, is_default: false },
          ),
      );
    },
    onSettled: () => setBusy(null),
  });

  const removeMethodMutation = useMutation({
    mutationFn: removePaymentMethod,
    onSuccess: (_data, id) => {
      queryClient.setQueryData<PaymentMethod[]>(
        queryKeys.billing.paymentMethods(),
        (prev = []) => {
          const remaining = prev.filter((m) => m.id !== id);
          const wasDefault = prev.find((m) => m.id === id)?.is_default;
          return wasDefault && remaining.length > 0
            ? remaining.map((m, i) => (i === 0 ? { ...m, is_default: true } : m))
            : remaining;
        },
      );
    },
    onSettled: () => setBusy(null),
  });

  async function handleAddCard() {
    setCardTouched(true);
    const numErr =
      digits.length === 0
        ? b.cardRequired
        : digits.length < 13
          ? b.cardLength
          : !luhnValid(digits)
            ? b.checksum
            : null;
    const expErr = expiry === "" ? b.expiryRequired : expiryError(expiry, b);
    const holdErr = holder.trim().length < 2 ? b.holderRequired : null;
    if (numErr || expErr || holdErr) {
      setBanner({ kind: "err", text: numErr ?? expErr ?? holdErr ?? b.checkFields });
      return;
    }
    const { month, year } = parseExpiry(expiry);
    const brand = detected === "unknown" ? "other" : detected;
    const last4 = digits.slice(-4);
    setBusy("add");
    setBanner(null);
    addCardMutation.mutate({
      brand,
      last4,
      month,
      year,
      holder: holder.trim() || undefined,
      makeDefault,
    });
  }

  function handleSetDefault(id: string) {
    setBusy(`default-${id}`);
    setDefaultMutation.mutate(id);
  }

  function handleRemove(id: string) {
    setBusy(`remove-${id}`);
    setConfirmDelete(null);
    removeMethodMutation.mutate(id);
  }

  const lowBalance = budget !== null && budget.balance_cents < 200;

  return (
    <div className="h-full overflow-y-auto space-y-5 px-4 py-4 sm:px-6 sm:py-6">
      <div>
        <Breadcrumbs items={[{ label: b.title }]} />
        <h1 className="mt-2 text-[20px] font-bold text-ink dark:text-fog">{b.title}</h1>
        <p className="mt-0.5 text-[13px] text-ink/65 dark:text-fog/65">
          {b.subtitle}
        </p>
      </div>

      <Link
        href="/dashboard/billing/credit"
        className="group flex items-center justify-between gap-3 rounded-[8px] border border-deep-violet/15 bg-deep-violet/[0.04] p-4 transition hover:border-deep-violet/30 hover:bg-deep-violet/[0.07] dark:border-violet-soft/20 dark:bg-violet-soft/5"
      >
        <div className="flex items-center gap-3">
          <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-[8px] bg-deep-violet text-white shadow-sm">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" className="h-5 w-5" aria-hidden>
              <rect x="3" y="6" width="18" height="12" rx="2" />
              <path d="M3 10h18" />
              <circle cx="7" cy="14" r="1" fill="currentColor" />
            </svg>
          </span>
          <div>
            <p className="text-[13px] font-bold text-ink dark:text-fog">{b.ledgerTitle}</p>
            <p className="text-[11px] text-ink/65 dark:text-fog/65">{b.ledgerDesc}</p>
          </div>
        </div>
        <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" className="h-4 w-4 shrink-0 text-deep-violet/75 transition group-hover:translate-x-0.5 dark:text-violet-soft/60" aria-hidden>
          <path d="M6 3l5 5-5 5" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </Link>

      {PAYMENTS_ENABLED && (
        <Link
          href="/dashboard/billing/topup"
          className="group flex items-center justify-between gap-3 rounded-[8px] border border-ink/[0.08] bg-white p-4 transition hover:border-deep-violet/30 dark:border-fog/[0.08] dark:bg-ink/60"
        >
          <div className="flex items-center gap-3">
            <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-[8px] bg-amber-500 text-white shadow-sm">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" className="h-5 w-5" aria-hidden>
                <path d="M12 5v14M5 12h14" strokeLinecap="round" />
              </svg>
            </span>
            <div>
              <p className="text-[13px] font-bold text-ink dark:text-fog">{b.topupTitle}</p>
              <p className="text-[11px] text-ink/65 dark:text-fog/65">{b.topupDesc}</p>
            </div>
          </div>
          <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" className="h-4 w-4 shrink-0 text-ink/65 transition group-hover:translate-x-0.5 dark:text-fog/65" aria-hidden>
            <path d="M6 3l5 5-5 5" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </Link>
      )}

      {banner && (
        <div
          role="status"
          className={`rounded-[8px] border p-3 text-[13px] ${
            banner.kind === "ok"
              ? "border-emerald-200 bg-emerald-50 text-emerald-700"
              : "border-red-200 bg-red-50 text-red-600"
          }`}
        >
          <div className="flex items-center justify-between gap-2">
            <span>{banner.text}</span>
            <button className="shrink-0 text-[12px] underline underline-offset-2" onClick={() => setBanner(null)}>
              {t.common.dismiss}
            </button>
          </div>
        </div>
      )}

      {loading ? (
        <div className="flex justify-center py-16">
          <LogoLoader size={28} />
        </div>
      ) : (
        <>
          <div className="relative overflow-hidden rounded-[8px] bg-gradient-to-br from-deep-violet via-[#4C1D95] to-ink p-5 text-white shadow-lg sm:p-6">
            <div className="pointer-events-none absolute -right-12 -top-12 h-44 w-44 rounded-full bg-white/10" aria-hidden />
            <div className="pointer-events-none absolute -bottom-16 -left-8 h-48 w-48 rounded-full bg-black/20" aria-hidden />
            <div className="relative flex flex-wrap items-end justify-between gap-4">
              <div>
                <p className="text-[11px] font-bold uppercase tracking-[0.14em] text-white/60">{b.currentPlan}</p>
                <p className="mt-1 text-[30px] font-black leading-none">{planLabel(plan, b.planNames)}</p>
                <p className="mt-2 max-w-md text-[12px] text-white/70">
                  {plan === "free-trial"
                    ? b.trialDesc
                    : plan === "free"
                      ? b.freeDesc
                      : fill(b.planDesc, { plan: planLabel(plan, b.planNames) })}
                </p>
              </div>
              <div className="text-right">
                <p className="text-[11px] font-bold uppercase tracking-[0.14em] text-white/60">{b.creditsLeft}</p>
                <p className="mt-1 font-display text-[30px] font-black tabular-nums leading-none">
                  {budget
                    ? HIDE_PRICING
                      ? `${fmtNum(Math.round((budget.balance_cents / 100) * (budget.credits_per_usd ?? 1000)), locale)} SC`
                      : fmtMoney(budget.balance_dollars, locale)
                    : "—"}
                </p>
                {HIDE_PRICING && (
                  <p className="mt-1.5 max-w-xs text-[11px] leading-relaxed text-white/60">
                    {b.scNote}
                  </p>
                )}
                {lowBalance ? (
                  <p className="mt-2 text-[12px] font-bold text-amber-300">
                    {b.lowBalance}
                  </p>
                ) : (
                  <p className="mt-2 text-[12px] text-white/70">{b.topupsWithSubs}</p>
                )}
              </div>
            </div>
          </div>

          {PAYMENTS_ENABLED && (
          <Section title={b.methodsTitle} subtitle={b.methodsSubtitle}>
            {methods.length === 0 ? (
              <p className="rounded-lg bg-ink/[0.03] px-3 py-3 text-[12px] text-ink/65 dark:bg-fog/[0.04] dark:text-fog/65">
                {b.noCards}
              </p>
            ) : (
              <ul className="space-y-2">
                {methods.map((m) => (
                  <li key={m.id} className="flex items-stretch gap-0 overflow-hidden rounded-[8px] border border-ink/[0.06] bg-white dark:border-fog/[0.06] dark:bg-ink">
                    <div className={`flex w-24 shrink-0 flex-col justify-between bg-gradient-to-br p-2.5 text-white ${brandGradient(m.brand)}`}>
                      <span className="text-[11px] font-black tracking-wide">{brandLabel(m.brand, b.cardFallback)}</span>
                      <span className="text-[10px] font-semibold tabular-nums text-white/85">
                        {String(m.exp_month).padStart(2, "0")}/{m.exp_year}
                      </span>
                    </div>
                    <div className="min-w-0 flex-1 px-3.5 py-3">
                      <p className="flex flex-wrap items-center gap-2 text-[14px] font-bold tabular-nums tracking-[0.06em] text-ink dark:text-fog">
                        •••• {m.last4}
                        {m.is_default && (
                          <span className="rounded-full bg-deep-violet/10 px-2 py-0.5 text-[10px] font-bold tracking-normal text-deep-violet">{b.defaultBadge}</span>
                        )}
                        {!m.verified && (
                          <span title={b.unverifiedTitle} className="rounded-full bg-amber-100 px-2 py-0.5 text-[10px] font-bold tracking-normal text-amber-700 dark:bg-amber-500/15 dark:text-amber-300">
                            {b.unverified}
                          </span>
                        )}
                      </p>
                      <p className="mt-0.5 truncate text-[11px] text-ink/65 dark:text-fog/65">
                        {m.holder_name ?? b.noHolder}
                        {m.expired && <span className="ml-1.5 font-bold text-red-600">{b.expiredBadge}</span>}
                      </p>
                    </div>
                    <div className="flex shrink-0 items-center gap-1.5 px-2.5">
                      {!m.is_default && (
                        <button
                          onClick={() => void handleSetDefault(m.id)}
                          disabled={busy !== null}
                          className="rounded-lg px-2 py-1 text-[11px] font-semibold text-deep-violet outline-none transition hover:bg-deep-violet/[0.06] focus-visible:ring-2 focus-visible:ring-deep-violet/40 disabled:opacity-40"
                        >
                          {busy === `default-${m.id}` ? "…" : b.setDefault}
                        </button>
                      )}
                      {confirmDelete === m.id ? (
                        <>
                          <button
                            onClick={() => void handleRemove(m.id)}
                            disabled={busy !== null}
                            className="rounded-lg bg-red-600 px-2 py-1 text-[11px] font-bold text-white disabled:opacity-40"
                          >
                            {b.confirm}
                          </button>
                          <button onClick={() => setConfirmDelete(null)} className="rounded-lg px-2 py-1 text-[11px] font-semibold text-ink/65">
                            {b.keep}
                          </button>
                        </>
                      ) : (
                        <button
                          onClick={() => setConfirmDelete(m.id)}
                          disabled={busy !== null}
                          className="rounded-lg px-2 py-1 text-[11px] font-semibold text-red-500 outline-none transition hover:bg-red-500/10 focus-visible:ring-2 focus-visible:ring-red-500/40 disabled:opacity-40"
                        >
                          {b.remove}
                        </button>
                      )}
                    </div>
                  </li>
                ))}
              </ul>
            )}

            <div className="rounded-[8px] border border-dashed border-ink/[0.1] p-4 dark:border-fog/[0.1]">
              <button
                type="button"
                onClick={() => setShowAddCard((v) => !v)}
                aria-expanded={showAddCard}
                className="flex w-full items-center justify-between gap-2 text-left"
              >
                <span className="text-[13px] font-bold text-ink dark:text-fog">{b.addCard}</span>
                <span
                  aria-hidden
                  className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-deep-violet/10 text-[15px] font-bold leading-none text-deep-violet transition-transform duration-200 ${showAddCard ? "rotate-45" : ""}`}
                >
                  +
                </span>
              </button>
              {!showAddCard ? (
                <p className="mt-1 text-[11px] text-ink/65 dark:text-fog/65">
                  {b.addCardHint}
                </p>
              ) : (
                <>
                <p className="mt-0.5 text-[11px] text-ink/65 dark:text-fog/65">
                  {b.addCardDetail}
                </p>
                  <div className="mt-3">
                    <CardPreview brand={detected} digits={digits} holder={holder} expiry={expiry} cardFallback={b.cardFallback} yourName={b.yourName} expiryPh={b.expiryHint} />
                  </div>
                  <div className="mt-3 grid gap-3 sm:grid-cols-2">
                    <div className="sm:col-span-2">
                      <Field
                        label={b.cardNumber}
                        required
                        hint={
                          digits.length === 0
                            ? undefined
                            : numberError
                              ? undefined
                              : detected !== "unknown" && detected !== "other"
                                ? fill(b.digitsLine, { brand: brandLabel(detected, b.cardFallback) })
                                : b.validNumber
                        }
                        error={cardTouched ? numberError : null}
                      >
                        <input
                          value={cardNumber}
                          onChange={(e) => {
                            const raw = e.target.value.replace(/[^0-9]/g, "");
                            const brand = detectBrand(raw);
                            const cap = brand !== "unknown" && brand !== "other" ? expectedCardLength(brand) : 19;
                            setCardNumber(raw.slice(0, cap).replace(/(\d{4})(?=\d)/g, "$1 "));
                          }}
                          disabled={busy !== null}
                          placeholder="4242 4242 4242 4242"
                          inputMode="numeric"
                          autoComplete="cc-number"
                          className={`${fieldInput(cardTouched && !!numberError)} tabular-nums tracking-[0.06em]`}
                        />
                      </Field>
                    </div>
                    <Field label={b.nameOnCard} required error={cardTouched ? holderError : null}>
                      <input value={holder} onChange={(e) => setHolder(e.target.value)} disabled={busy !== null} placeholder="SARA AHMED" autoComplete="cc-name" className={fieldInput(cardTouched && !!holderError)} />
                    </Field>
                    <Field label={b.expiry} required hint={b.expiryHint} error={cardTouched ? expiryErr : null}>
                      <input
                        value={expiry}
                        onChange={(e) => setExpiry(formatExpiryInput(e.target.value))}
                        disabled={busy !== null}
                        placeholder="08/27"
                        inputMode="numeric"
                        autoComplete="cc-exp"
                        className={`${fieldInput(cardTouched && !!expiryErr)} tabular-nums`}
                      />
                    </Field>
                  </div>
                  <label className="mt-3 flex cursor-pointer items-center gap-2 text-[12px] font-medium text-ink/60 dark:text-fog/60">
                    <input type="checkbox" checked={makeDefault} onChange={(e) => setMakeDefault(e.target.checked)} disabled={busy !== null} className="h-4 w-4 rounded border-ink/20 text-deep-violet focus:ring-deep-violet/40" />
                    {b.makeDefault}{methods.length === 0 ? b.firstIsDefault : ""}
                  </label>
                  <div className="mt-3 flex gap-2">
                    <button
                      onClick={() => void handleAddCard()}
                      disabled={busy !== null}
                      className="rounded-[8px] bg-deep-violet px-4 py-2 text-[12px] font-bold text-white transition hover:bg-deep-violet/90 disabled:opacity-40"
                    >
                      {busy === "add" ? b.saving : b.saveCard}
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setShowAddCard(false);
                        setCardTouched(false);
                        setCardNumber("");
                        setExpiry("");
                        setHolder("");
                        setMakeDefault(false);
                      }}
                      disabled={busy !== null}
                      className="rounded-[8px] px-4 py-2 text-[12px] font-semibold text-ink/65 transition hover:bg-ink/[0.04] disabled:opacity-40 dark:text-fog/65 dark:hover:bg-fog/[0.06]"
                    >
                      {t.common.cancel}
                    </button>
                  </div>
                </>
              )}
            </div>
          </Section>
          )}
        </>
      )}
    </div>
  );
}
