"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { use, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  adminFetch,
  downloadTenantExport,
  fetchTenantDelivery,
  purgeTenant,
  reactivateTenant,
  suspendTenant,
  type AdminTenantDetail,
  type DeliveryReconciliation,
} from "@/lib/admin-api";
import {
  assignSubscriptionTerm,
  changeTenantPlan,
  fetchPlanFeatures,
  fetchPlans,
  fetchSubscriptionConfig,
  fetchSubscriptionTerms,
  fetchTenantBilling,
  fetchTenantEntitlements,
  fetchTenantXUsage,
  saveTenantXLimits,
  type XUsageSummary,
  grantTenantCredit,
  reconcileWallet,
  saveSubscriptionConfig,
  saveTenantFeatures,
  setSubscriptionStatus,
  type AdminPlan,
  type PlanFeatureSpec,
  type SubscriptionTerm,
  type TenantBilling,
  type TenantEntitlements,
  type WalletReconcileResult,
} from "@/lib/billing-api";

type Review = AdminTenantDetail["recent_reviews"][number];

interface TenantUsage {
  days: number;
  totals: { calls: number; prompt_tokens: number; completion_tokens: number; total_tokens: number; avg_latency_ms: number };
  by_model: { model: string; api_model: string; calls: number; total_tokens: number; avg_latency_ms: number }[];
  by_purpose: { purpose: string; calls: number; total_tokens: number }[];
  daily: { day: string; total_tokens: number; calls: number }[];
}

function fmtDate(iso: string | null): string {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
  } catch { return iso; }
}
function fmtDateTime(iso: string | null): string {
  if (!iso) return "—";
  try { return new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }); } catch { return iso; }
}
function fmtRelative(iso: string | null): string {
  if (!iso) return "never";
  const d = new Date(iso);
  const diff = Date.now() - d.getTime();
  if (diff < 60_000) return "just now";
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)}m ago`;
  if (diff < 86_400_000) return `${Math.floor(diff / 3_600_000)}h ago`;
  if (diff < 2_592_000_000) return `${Math.floor(diff / 86_400_000)}d ago`;
  return fmtDate(iso);
}
function initialsFromTenant(t: AdminTenantDetail): string {
  const a = (t.first_name?.[0] ?? t.email[0] ?? "?").toUpperCase();
  const b = (t.last_name?.[0] ?? t.email[1] ?? "").toUpperCase();
  return (a + (b && b !== a ? b : "")).slice(0, 2);
}
function sentimentStyle(s: string): string {
  const v = s.toLowerCase();
  if (v.includes("pos")) return "bg-emerald-50 text-emerald-700 ring-emerald-200";
  if (v.includes("neg")) return "bg-red-50 text-red-700 ring-red-200";
  if (v.includes("mix") || v.includes("neu")) return "bg-amber-50 text-amber-700 ring-amber-200";
  return "bg-ink/[0.06] text-ink/60 ring-ink/10";
}
function statusStyle(s: string): string {
  const v = s.toLowerCase();
  if (v === "published") return "bg-emerald-500 text-white";
  if (v === "scheduled") return "bg-sky-500 text-white";
  if (v === "draft") return "bg-amber-400 text-white";
  if (v === "failed") return "bg-red-500 text-white";
  if (v === "pending") return "bg-violet-500 text-white";
  return "bg-ink/10 text-ink/60";
}
function fmtCents(c: number): string {
  const sign = c < 0 ? "-" : "";
  const abs = Math.abs(c);
  return `${sign}$${(abs / 100).toFixed(2)}`;
}
function fmt(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(2)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}K`;
  return String(n);
}
function fmtMs(ms: number): string { return ms >= 1000 ? `${(ms / 1000).toFixed(1)}s` : `${ms}ms`; }

function Stars({ rating }: { rating: number }) {
  const n = Math.max(0, Math.min(5, Math.round(rating)));
  return (
    <span role="img" aria-label={`${rating} out of 5 stars`} className="inline-flex">
      {Array.from({ length: 5 }).map((_, i) => (
        <svg key={i} width="11" height="11" viewBox="0 0 24 24" fill={i < n ? "currentColor" : "none"} className={i < n ? "text-amber-500" : "text-ink/15"} aria-hidden>
          <path d="M12 3.6l1.9 3.9 4.3.6-3.1 3 0.7 4.3L12 13.5 8.2 15.4l0.7-4.3-3.1-3 4.3-.6L12 3.6z" stroke="currentColor" strokeWidth="1.3" strokeLinejoin="round" />
        </svg>
      ))}
    </span>
  );
}

function MiniArea({ points }: { points: { x: string; y: number }[] }) {
  const W = 520, H = 86, PAD = 26;
  const max = Math.max(1, ...points.map((p) => p.y));
  const n = Math.max(1, points.length - 1);
  const px = (i: number) => PAD + (i / n) * (W - PAD * 2);
  const py = (v: number) => H - 14 - (v / max) * (H - 28);
  const line = points.map((p, i) => `${i === 0 ? "M" : "L"}${px(i).toFixed(1)},${py(p.y).toFixed(1)}`).join(" ");
  const area = `${line} L${px(points.length - 1).toFixed(1)},${(H - 14).toFixed(1)} L${PAD},${(H - 14).toFixed(1)} Z`;
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="mt-2 w-full text-ink" role="img" aria-label="Daily token trend">
      <line x1={PAD} x2={W - PAD} y1={py(max)} y2={py(max)} stroke="currentColor" strokeOpacity={0.06} />
      <path d={area} opacity={0.1} style={{ fill: "var(--ui-ink)" }} />
      <path d={line} fill="none" strokeWidth={1.6} strokeLinejoin="round" style={{ stroke: "var(--ui-ink)" }} />
      {points.map((p, i) => <circle key={i} cx={px(i)} cy={py(p.y)} r={1.4} style={{ fill: "var(--ui-ink)" }}><title>{`${p.x}: ${p.y.toLocaleString()}`}</title></circle>)}
      <text x={PAD} y={H - 3} fontSize={8.5} fill="currentColor" opacity={0.35}>{points[0]?.x ?? ""}</text>
      <text x={W - PAD} y={H - 3} textAnchor="end" fontSize={8.5} fill="currentColor" opacity={0.35}>{points[points.length - 1]?.x ?? ""}</text>
    </svg>
  );
}

const FOCUS_RING = "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-deep-violet";

export default function AdminTenantDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const [tenant, setTenant] = useState<AdminTenantDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [selected, setSelected] = useState<Review | null>(null);
  const [usage, setUsage] = useState<TenantUsage | null>(null);
  const [usageDays, setUsageDays] = useState(30);
  const [usageLoading, setUsageLoading] = useState(true);
  const [usageError, setUsageError] = useState<string | null>(null);
  const [delivery, setDelivery] = useState<DeliveryReconciliation | null>(null);
  const [deliveryDays, setDeliveryDays] = useState(30);
  const [deliveryLoading, setDeliveryLoading] = useState(true);
  const [deliveryError, setDeliveryError] = useState<string | null>(null);

  const [billing, setBilling] = useState<TenantBilling | null>(null);  const [billingLoading, setBillingLoading] = useState(true);
  const [billingError, setBillingError] = useState<string | null>(null);
  const [reconcileDry, setReconcileDry] = useState(true);
  const [reconciling, setReconciling] = useState(false);
  const [reconcileResult, setReconcileResult] = useState<WalletReconcileResult | null>(null);
  const [reconcileError, setReconcileError] = useState<string | null>(null);

  // Manual AI credit top-up (works for free-trial and enterprise tenants).
  const [creditAmount, setCreditAmount] = useState("25");
  const [creditNote, setCreditNote] = useState("");
  const [creditBusy, setCreditBusy] = useState(false);
  const [creditMessage, setCreditMessage] = useState<string | null>(null);
  const [creditError, setCreditError] = useState<string | null>(null);
  const creditKeyRef = useRef<string>("");

  // Workspace lifecycle: suspend, export-before-delete, permanent purge.
  const router = useRouter();
  const [lifecycleBusy, setLifecycleBusy] = useState<null | "suspend" | "reactivate" | "export" | "purge">(null);
  const [lifecycleError, setLifecycleError] = useState<string | null>(null);
  const [lifecycleNotice, setLifecycleNotice] = useState<string | null>(null);
  const [suspendReason, setSuspendReason] = useState("");
  const [purgeOpen, setPurgeOpen] = useState(false);
  const [purgeConfirm, setPurgeConfirm] = useState("");

  // Plan + per-tenant feature overrides
  const [ent, setEnt] = useState<TenantEntitlements | null>(null);
  const [entLoading, setEntLoading] = useState(true);
  const [entError, setEntError] = useState<string | null>(null);
  const [catalog, setCatalog] = useState<PlanFeatureSpec[]>([]);
  const [planOpen, setPlanOpen] = useState(false);
  const [draft, setDraft] = useState<Record<string, boolean>>({});
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  // Direct plan switch (grant-plan): no tenant request involved.
  const [planPlans, setPlanPlans] = useState<AdminPlan[]>([]);
  const [planSlugDraft, setPlanSlugDraft] = useState("");
  const [switching, setSwitching] = useState(false);
  const [switchMsg, setSwitchMsg] = useState<string | null>(null);
  const planSwitchKeyRef = useRef("");

  // X (Twitter) usage metering: monthly caps + per-tenant overrides/bonuses.
  const [xUsage, setXUsage] = useState<XUsageSummary | null>(null);
  const [xLoading, setXLoading] = useState(true);
  const [xError, setXError] = useState<string | null>(null);
  const [xLimitDraft, setXLimitDraft] = useState<Record<string, string>>({});
  const [xBonusDraft, setXBonusDraft] = useState<Record<string, string>>({});
  const [xSaving, setXSaving] = useState(false);
  const [xMsg, setXMsg] = useState<string | null>(null);

  // Paid term (wire transfer): months, money received and bank reference.
  const [terms, setTerms] = useState<SubscriptionTerm[]>([]);
  const [termMonths, setTermMonths] = useState("12");
  const [termAmount, setTermAmount] = useState("");
  const [termRef, setTermRef] = useState("");
  const [termNote, setTermNote] = useState("");
  const [termBusy, setTermBusy] = useState(false);
  const [termMsg, setTermMsg] = useState<string | null>(null);
  const [termError, setTermError] = useState<string | null>(null);
  const termKeyRef = useRef("");
  const [graceDays, setGraceDays] = useState("3");
  const [graceMsg, setGraceMsg] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    adminFetch<AdminTenantDetail>(`/api/v1/admin/tenants/${encodeURIComponent(id)}`)
      .then((t) => { if (!cancelled) setTenant(t); })
      .catch((e) => { if (!cancelled) setError(e instanceof Error ? e.message : "Load failed."); });
    return () => { cancelled = true; };
  }, [id]);

  // Per-tenant usage with a global-rollup fallback when the API build predates
  // the per-tenant endpoint. Promise chain only — safe inside the effect.
  useEffect(() => {
    let cancelled = false;
    adminFetch<TenantUsage>(`/api/v1/admin/tenants/${encodeURIComponent(id)}/usage?days=${usageDays}`)
      .then((u) => { if (!cancelled) { setUsage(u); setUsageLoading(false); } })
      .catch((e: unknown) => {
        if (cancelled) return;
        const msg = e instanceof Error ? e.message : "Usage load failed";
        const isNotFound = msg.includes("Not Found") || msg.includes("404") || msg.includes("Tenant not found");
        if (!isNotFound) {
          setUsageError(msg);
          setUsage(null);
          setUsageLoading(false);
          return;
        }
        adminFetch<{
          per_tenant: { tenant_id: string | null; email: string; calls: number; total_tokens: number; avg_latency_ms: number; last_seen: string | null }[];
        }>(`/api/v1/admin/usage/overview?days=${usageDays}`)
          .then((global) => {
            if (cancelled) return;
            const row = global.per_tenant.find((t) => t.tenant_id === id);
            setUsage({
              days: usageDays,
              totals: {
                calls: row?.calls ?? 0,
                prompt_tokens: 0,
                completion_tokens: 0,
                total_tokens: row?.total_tokens ?? 0,
                avg_latency_ms: row?.avg_latency_ms ?? 0,
              },
              by_model: [],
              by_purpose: [],
              daily: [],
            });
            if (row) setUsageError("Detailed per-tenant history needs an API restart — showing the global rollup. Restart the API for the full chart.");
            setUsageLoading(false);
          })
          .catch(() => {
            if (!cancelled) {
              setUsageError(msg);
              setUsage(null);
              setUsageLoading(false);
            }
          });
      });
    return () => { cancelled = true; };
  }, [id, usageDays]);

  // Meta delivery reconciliation: provider-confirmed vs our rows.
  useEffect(() => {
    let cancelled = false;
    setDeliveryLoading(true);
    setDeliveryError(null);
    fetchTenantDelivery(id, deliveryDays)
      .then((d) => { if (!cancelled) { setDelivery(d); setDeliveryLoading(false); } })
      .catch((e) => { if (!cancelled) { setDeliveryError(e instanceof Error ? e.message : "Delivery stats failed."); setDeliveryLoading(false); } });
    return () => { cancelled = true; };
  }, [id, deliveryDays]);

  // billing ledger for this tenant
  useEffect(() => {    let cancelled = false;
    setBillingLoading(true);
    setBillingError(null);
    fetchTenantBilling(id)
      .then((b) => { if (!cancelled) { setBilling(b); setBillingLoading(false); } })
      .catch((e) => { if (!cancelled) { setBillingError(e instanceof Error ? e.message : "Billing load failed."); setBillingLoading(false); } });
    return () => { cancelled = true; };
  }, [id]);

  const reloadBilling = useCallback(async () => {
    setBillingLoading(true);
    setBillingError(null);
    try {
      const next = await fetchTenantBilling(id);
      setBilling(next);
      return next;
    } catch (e) {
      setBillingError(e instanceof Error ? e.message : "Billing load failed.");
      return null;
    } finally {
      setBillingLoading(false);
    }
  }, [id]);

  // Plan + per-tenant overrides for this tenant.
  const loadEntitlements = useCallback(async () => {
    setEntLoading(true);
    setEntError(null);
    try {
      const next = await fetchTenantEntitlements(id);
      setEnt(next);
      return next;
    } catch (e) {
      setEntError(e instanceof Error ? e.message : "Plan load failed.");
      return null;
    } finally {
      setEntLoading(false);
    }
  }, [id]);

  useEffect(() => {
    let cancelled = false;
    setEntLoading(true);
    setEntError(null);
    fetchTenantEntitlements(id)
      .then((e) => { if (!cancelled) { setEnt(e); setEntLoading(false); } })
      .catch((e) => { if (!cancelled) { setEntError(e instanceof Error ? e.message : "Plan load failed."); setEntLoading(false); } });
    return () => { cancelled = true; };
  }, [id]);

  // The feature catalog is static — fetch it the first time the modal opens.
  useEffect(() => {
    if (!planOpen || catalog.length > 0) return;
    let cancelled = false;
    fetchPlanFeatures()
      .then((rows) => { if (!cancelled) setCatalog(rows); })
      .catch((e) => { if (!cancelled) setSaveError(e instanceof Error ? e.message : "Feature catalog load failed."); });
    return () => { cancelled = true; };
  }, [planOpen, catalog.length]);

  useEffect(() => {
    if (!planOpen) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setPlanOpen(false); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [planOpen]);

  const openPlan = useCallback(() => {
    setSaveError(null);
    setSwitchMsg(null);
    setDraft({ ...(ent?.features_override ?? {}) });
    setPlanSlugDraft(ent?.plan_slug ?? "");
    setPlanOpen(true);
  }, [ent]);

  // Load active plan list lazily for the direct plan switch.
  useEffect(() => {
    if (!planOpen || planPlans.length > 0) return;
    let cancelled = false;
    fetchPlans()
      .then((plans) => {
        if (!cancelled) setPlanPlans((plans ?? []).filter((p) => p.is_active));
      })
      .catch(() => { /* list stays empty; select disabled */ });
    return () => { cancelled = true; };
  }, [planOpen, planPlans.length]);

  const applyPlanSwitch = useCallback(async () => {
    if (!planSlugDraft || planSlugDraft === ent?.plan_slug) return;
    const target = planPlans.find((plan) => plan.slug === planSlugDraft);
    if (!target) return;
    const credit = Math.max(0, target.included_credit_cents ?? 0);
    const confirmation = credit > 0
      ? `Switch to ${target.name} and add ${fmtCents(credit)} AI credit?`
      : `Switch this tenant to ${target.name}?`;
    if (!window.confirm(confirmation)) return;
    setSwitching(true);
    setSaveError(null);
    setSwitchMsg(null);
    if (!planSwitchKeyRef.current) {
      planSwitchKeyRef.current = typeof crypto !== "undefined" && crypto.randomUUID
        ? crypto.randomUUID()
        : `plan-switch-${Date.now()}-${Math.random().toString(36).slice(2)}`;
    }
    try {
      const result = await changeTenantPlan(id, planSlugDraft, planSwitchKeyRef.current);
      const [fresh, wallet] = await Promise.all([loadEntitlements(), reloadBilling()]);
      const planSlug = fresh?.plan_slug ?? result.plan_slug ?? planSlugDraft;
      const planName = fresh?.plan_name ?? result.plan_name ?? target.name;
      const granted = Math.max(0, result.granted_credit_cents ?? 0);
      const balance = wallet?.balance_cents ?? result.balance_cents ?? null;
      setPlanSlugDraft(planSlug);
      setSwitchMsg(result.duplicate
        ? "This plan switch was already applied; no second credit grant was made."
        : granted > 0
          ? `Switched to ${planName}. ${fmtCents(granted)} credit added${balance !== null ? `; new balance ${fmtCents(balance)}` : ""}.`
          : `Switched to ${planName}. Feature baseline below reflects the new plan.`);
      setTenant((prev) => prev ? {
        ...prev,
        plan: planSlug,
        ai_credit_cents: balance ?? prev.ai_credit_cents,
      } : prev);
      planSwitchKeyRef.current = "";
    } catch (e) {
      setSaveError(e instanceof Error ? e.message : "Plan switch failed.");
    } finally {
      setSwitching(false);
    }
  }, [id, planSlugDraft, ent, planPlans, loadEntitlements, reloadBilling]);

  // X usage + limits for this tenant.
  const loadXUsage = useCallback(async () => {
    setXLoading(true);
    setXError(null);
    try {
      const next = await fetchTenantXUsage(id);
      setXUsage(next);
      const limits: Record<string, string> = {};
      const bonuses: Record<string, string> = {};
      for (const a of next.actions) {
        if (a.has_override) limits[a.key] = a.override_limit === null ? "unlimited" : String(a.override_limit);
        if (a.bonus > 0) bonuses[a.key] = String(a.bonus);
      }
      setXLimitDraft(limits);
      setXBonusDraft(bonuses);
      return next;
    } catch (e) {
      setXError(e instanceof Error ? e.message : "X usage load failed.");
      return null;
    } finally {
      setXLoading(false);
    }
  }, [id]);

  useEffect(() => { void loadXUsage(); }, [loadXUsage]);

  const saveXLimits = useCallback(async () => {
    if (!xUsage) return;
    const limits: Record<string, number | null> = {};
    const bonuses: Record<string, number> = {};
    const clearLimits: string[] = [];
    for (const a of xUsage.actions) {
      const rawLimit = (xLimitDraft[a.key] ?? "").trim().toLowerCase();
      if (rawLimit === "unlimited") limits[a.key] = null;
      else if (rawLimit !== "") {
        const n = Number(rawLimit);
        if (!Number.isFinite(n) || n < 0) { setXError(`Limit for "${a.label}" must be a number, "unlimited", or blank.`); return; }
        limits[a.key] = Math.round(n);
      } else if (a.has_override) clearLimits.push(a.key);
      const rawBonus = (xBonusDraft[a.key] ?? "").trim();
      if (rawBonus !== "") {
        const n = Number(rawBonus);
        if (!Number.isFinite(n) || n < 0) { setXError(`Bonus for "${a.label}" must be 0 or more.`); return; }
        bonuses[a.key] = Math.round(n);
      } else if (a.bonus > 0) {
        // Clearing the field removes an existing bonus; the backend drops a 0.
        bonuses[a.key] = 0;
      }
    }
    setXSaving(true);
    setXError(null);
    setXMsg(null);
    try {
      await saveTenantXLimits(id, { limits, bonuses, clear_limits: clearLimits });
      await loadXUsage();
      setXMsg("X limits saved — the new caps apply immediately, including for usage already spent this month.");
    } catch (e) {
      setXError(e instanceof Error ? e.message : "Save failed.");
    } finally {
      setXSaving(false);
    }
  }, [id, xUsage, xLimitDraft, xBonusDraft, loadXUsage]);

  useEffect(() => {
    let cancelled = false;
    fetchSubscriptionTerms(id)
      .then((rows) => { if (!cancelled) setTerms(rows); })
      .catch(() => { if (!cancelled) setTerms([]); });
    fetchSubscriptionConfig()
      .then((cfg) => { if (!cancelled) setGraceDays(String(cfg.subscription_grace_days)); })
      .catch(() => { /* keep the default */ });
    return () => { cancelled = true; };
  }, [id]);

  const applyTerm = useCallback(async () => {
    const months = Number(termMonths);
    const planSlug = planSlugDraft || ent?.plan_slug;
    if (!planSlug) { setTermError("Pick a plan first."); return; }
    if (!Number.isFinite(months) || months < 1 || months > 36) {
      setTermError("Term must be 1–36 months.");
      return;
    }
    const amount = Math.max(0, Math.round(Number(termAmount || "0") * 100));
    if (!Number.isFinite(amount)) { setTermError("Amount must be a number."); return; }
    const planName = planPlans.find((p) => p.slug === planSlug)?.name ?? ent?.plan_name ?? planSlug;
    if (!window.confirm(`Assign ${months} month${months === 1 ? "" : "s"} of ${planName} for ${fmtCents(amount)}?`)) return;
    setTermBusy(true);
    setTermError(null);
    setTermMsg(null);
    if (!termKeyRef.current) {
      termKeyRef.current = typeof crypto !== "undefined" && crypto.randomUUID
        ? crypto.randomUUID()
        : `term-${id}-${Date.now()}-${Math.random().toString(36).slice(2)}`;
    }
    try {
      const term = await assignSubscriptionTerm(id, {
        plan_slug: planSlug,
        months,
        amount_cents: amount,
        payment_reference: termRef.trim() || null,
        note: termNote.trim() || null,
        idempotency_key: termKeyRef.current,
      });
      setTerms((prev) => [term, ...prev]);
      setTermAmount(""); setTermRef(""); setTermNote("");
      termKeyRef.current = "";
      setTermMsg(`Term saved: ${months} months, ends ${fmtDate(term.period_end)}.`);
      await Promise.all([loadEntitlements(), reloadBilling()]);
    } catch (e) {
      setTermError(e instanceof Error ? e.message : "Could not save the term.");
    } finally {
      setTermBusy(false);
    }
  }, [
    id, termMonths, termAmount, termRef, termNote, planSlugDraft, ent,
    planPlans, loadEntitlements, reloadBilling,
  ]);

  const changeSubStatus = useCallback(async (status: "active" | "canceled" | "expired") => {
    if (!window.confirm(`Set this subscription to "${status}"?`)) return;
    setTermBusy(true);
    setTermError(null);
    setTermMsg(null);
    try {
      await setSubscriptionStatus(id, status);
      await Promise.all([loadEntitlements(), reloadBilling()]);
      setTermMsg(`Subscription ${status === "canceled" ? "will end at the period end" : status}.`);
    } catch (e) {
      setTermError(e instanceof Error ? e.message : "Could not change the status.");
    } finally {
      setTermBusy(false);
    }
  }, [id, loadEntitlements, reloadBilling]);

  const saveGrace = useCallback(async () => {
    const days = Number(graceDays);
    if (!Number.isFinite(days) || days < 0 || days > 90) {
      setGraceMsg("Grace must be 0–90 days.");
      return;
    }
    try {
      const cfg = await saveSubscriptionConfig(days);
      setGraceDays(String(cfg.subscription_grace_days));
      setGraceMsg("Saved.");
      await loadEntitlements();
    } catch (e) {
      setGraceMsg(e instanceof Error ? e.message : "Save failed.");
    }
  }, [graceDays, loadEntitlements]);

  /**
   * A key is only stored when it differs from the plan baseline. An override
   * equal to the plan would change nothing yet still put the tenant on the
   * Special list, so we drop it and let the tenant inherit again.
   */
  const setFeature = useCallback((key: string, planDefault: boolean, next: boolean) => {
    setDraft((prev) => {
      const out = { ...prev };
      if (next === planDefault) delete out[key];
      else out[key] = next;
      return out;
    });
  }, []);

  const savePlan = useCallback(async () => {
    setSaving(true);
    setSaveError(null);
    try {
      await saveTenantFeatures(id, draft);
      const fresh = await fetchTenantEntitlements(id);
      setEnt(fresh);
      setPlanOpen(false);
    } catch (e) {
      setSaveError(e instanceof Error ? e.message : "Save failed.");
    } finally {
      setSaving(false);
    }
  }, [id, draft]);

  const runReconcile = useCallback(async () => {
    setReconciling(true);
    setReconcileError(null);
    setReconcileResult(null);
    try {
      const r = await reconcileWallet(id, reconcileDry);
      setReconcileResult(r);
      if (!reconcileDry) reloadBilling();
    } catch (e) {
      setReconcileError(e instanceof Error ? e.message : "Reconcile failed.");
    } finally {
      setReconciling(false);
    }
  }, [id, reconcileDry, reloadBilling]);

  const addCredit = useCallback(async () => {
    const dollars = Number(creditAmount);
    if (!Number.isFinite(dollars) || dollars <= 0) {
      setCreditError("Enter a positive dollar amount.");
      return;
    }
    const cents = Math.round(dollars * 100);
    if (cents > 1_000_000) {
      setCreditError("The per-grant limit is $10,000.");
      return;
    }
    setCreditBusy(true);
    setCreditError(null);
    setCreditMessage(null);
    if (!creditKeyRef.current) {
      creditKeyRef.current =
        typeof crypto !== "undefined" && crypto.randomUUID
          ? crypto.randomUUID()
          : `topup-${Date.now()}-${Math.random().toString(36).slice(2)}`;
    }
    try {
      const result = await grantTenantCredit(
        id,
        cents,
        creditNote.trim() || null,
        creditKeyRef.current,
      );
      creditKeyRef.current = "";
      setCreditMessage(
        result.duplicate
          ? "This top-up was already applied — no second grant was made."
          : `${fmtCents(result.granted_cents)} added. New balance: ${fmtCents(result.balance_cents)}.`,
      );
      setCreditNote("");
      setCreditAmount("25");
      await reloadBilling();
      await loadEntitlements();
    } catch (e) {
      setCreditError(e instanceof Error ? e.message : "Top-up failed.");
    } finally {
      setCreditBusy(false);
    }
  }, [creditAmount, creditNote, id, loadEntitlements, reloadBilling]);

  const runLifecycle = useCallback(
    async (
      action: "suspend" | "reactivate" | "export" | "purge",
      fn: () => Promise<unknown>,
      successMessage: string,
    ) => {
      setLifecycleBusy(action);
      setLifecycleError(null);
      setLifecycleNotice(null);
      try {
        await fn();
        setLifecycleNotice(successMessage);
      } catch (e) {
        setLifecycleError(e instanceof Error ? e.message : "Action failed.");
      } finally {
        setLifecycleBusy(null);
      }
    },
    [],
  );

  const handleSuspend = useCallback(() => {
    void runLifecycle(
      "suspend",
      async () => {
        const updated = await suspendTenant(id, suspendReason);
        setTenant(updated);
        setSuspendReason("");
      },
      "Workspace suspended. Every member is signed out and blocked.",
    );
  }, [id, runLifecycle, suspendReason]);

  const handleReactivate = useCallback(() => {
    void runLifecycle(
      "reactivate",
      async () => {
        const updated = await reactivateTenant(id);
        setTenant(updated);
      },
      "Workspace reactivated. Members can sign in again.",
    );
  }, [id, runLifecycle]);

  const handleExport = useCallback(() => {
    void runLifecycle(
      "export",
      () => downloadTenantExport(id),
      "Export downloaded.",
    );
  }, [id, runLifecycle]);

  const handlePurge = useCallback(() => {
    void runLifecycle(
      "purge",
      async () => {
        await purgeTenant(id, purgeConfirm);
        setPurgeOpen(false);
        router.push("/tenants");
      },
      "Workspace deleted.",
    );
  }, [id, purgeConfirm, router, runLifecycle]);

  const retryUsage = useCallback(() => {
    setUsageLoading(true);
    setUsageError(null);
    adminFetch<TenantUsage>(`/api/v1/admin/tenants/${encodeURIComponent(id)}/usage?days=${usageDays}`)
      .then((u) => { setUsage(u); })
      .catch((e: unknown) => {
        setUsageError(e instanceof Error ? e.message : "Usage load failed");
        setUsage(null);
      })
      .finally(() => setUsageLoading(false));
  }, [id, usageDays]);

  // close modal on Escape
  useEffect(() => {
    if (!selected) return;
    const h = (e: KeyboardEvent) => { if (e.key === "Escape") setSelected(null); };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [selected]);

  const overrideCount = Object.keys(ent?.features_override ?? {}).length;

  // usage momentum, derived outside render
  const growth = useMemo(() => {
    if (!usage || usage.daily.length < 2) return null;
    const mid = Math.floor(usage.daily.length / 2);
    const first = usage.daily.slice(0, mid).reduce((s, d) => s + d.total_tokens, 0);
    const second = usage.daily.slice(mid).reduce((s, d) => s + d.total_tokens, 0);
    return first ? Math.round(((second - first) / first) * 100) : 0;
  }, [usage]);

  if (error) {
    return (
      <div className="panel p-10 text-center">
        <p className="text-[14px] font-bold text-ink">{error}</p>
        <p className="mt-1 text-[12px] text-ink/45">Tenant ID: {id}</p>
        <Link href="/tenants" className={`mt-4 inline-flex rounded-[2px] bg-deep-violet px-4 py-2 text-[12px] font-bold text-white hover:bg-deep-violet/90 ${FOCUS_RING}`}>← Back to tenants</Link>
      </div>
    );
  }
  if (!tenant) {
    return (
      <div className="space-y-4" aria-hidden aria-label="Loading tenant">
        <div className="h-6 w-40 animate-pulse rounded-full bg-[var(--ui-sunken)]" />
        <div className="panel h-24 animate-pulse" />
        <div className="panel h-52 animate-pulse" />
        <div className="grid gap-3 lg:grid-cols-2">
          <div className="panel h-64 animate-pulse" />
          <div className="panel h-64 animate-pulse" />
        </div>
      </div>
    );
  }

  const name = [tenant.first_name, tenant.last_name].filter(Boolean).join(" ");
  const displayName = name || tenant.email.split("@")[0];
  const maxModelTokens = Math.max(1, ...(usage?.by_model.map((m) => m.total_tokens) ?? [1]));
  const targetPlan = planPlans.find((plan) => plan.slug === planSlugDraft);

  const stage: 1 | 2 | 3 = tenant.has_connection ? 3 : tenant.email_verified ? 2 : 1;
  const stageLabel = stage === 3 ? "Active" : stage === 2 ? "Verified · unconnected" : "Signed up · unverified";
  const stagePill =
    stage === 3
      ? "bg-emerald-50 text-emerald-700 ring-1 ring-emerald-200"
      : stage === 2
        ? "bg-sky-50 text-sky-700 ring-1 ring-sky-200"
        : "bg-amber-50 text-amber-700 ring-1 ring-amber-200";

  // review facts from the recent sample
  const reviewCount = tenant.recent_reviews.length;
  const avgRating = reviewCount > 0 ? tenant.recent_reviews.reduce((s, r) => s + r.rating, 0) / reviewCount : 0;
  const repliedCount = tenant.recent_reviews.filter((r) => r.replied).length;
  const replyRate = reviewCount > 0 ? Math.round((repliedCount / reviewCount) * 100) : 0;
  const publishedRecent = tenant.recent_posts.filter((p) => p.status.toLowerCase() === "published").length;

  return (
    <div className="space-y-5">
      {/* ── breadcrumb ─────────────────────────────────────── */}
      <nav aria-label="Breadcrumb" className="admin-rise flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 text-[12px]">
          <Link
            href="/tenants"
            className={`inline-flex items-center gap-1.5 rounded-full bg-[var(--ui-surface)] px-3 py-1.5 font-semibold text-ink/60 ring-1 ring-[var(--ui-line)] transition hover:bg-ink/[0.03] hover:text-ink ${FOCUS_RING}`}
          >
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" aria-hidden><path d="M14.5 6l-6 6 6 6" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" /></svg>
            Tenants
          </Link>
          <span className="text-ink/20" aria-hidden>›</span>
          <span className="max-w-[260px] truncate font-semibold text-ink" title={tenant.email}>{tenant.email}</span>
        </div>
        <div className="flex items-center gap-2">
          <span className="hidden truncate rounded-full bg-ink/[0.04] px-2.5 py-1 font-mono text-[11px] text-ink/50 sm:inline-flex" title={tenant.id}>
            {tenant.id.slice(0, 8)}…{tenant.id.slice(-4)}
          </span>
          <button
            onClick={async () => {
              try {
                await navigator.clipboard.writeText(tenant.id);
                setCopied(true);
                setTimeout(() => setCopied(false), 1400);
              } catch { /* clipboard unavailable */ }
            }}
            aria-live="polite"
            className={`rounded-[2px] border border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-3 py-1.5 text-[11px] font-semibold text-ink/60 transition hover:border-[var(--ui-ink)] hover:text-ink ${FOCUS_RING}`}
          >
            {copied ? "Copied!" : "Copy ID"}
          </button>
        </div>
      </nav>

      {/* ── identity + lede ────────────────────────────────── */}
      <div className="admin-rise" style={{ animationDelay: "70ms" }}>
        <div className="flex flex-wrap items-center gap-3">
          <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-[2px] bg-deep-violet text-[15px] font-black tracking-tight text-white" aria-hidden>
            {initialsFromTenant(tenant)}
          </div>
          <div className="min-w-0">
            <h1 className="truncate text-[22px] font-bold leading-none tracking-tight text-ink" title={tenant.email}>
              {displayName}
            </h1>
            <p className="mt-1 truncate text-[12px] text-ink/50" title={tenant.email}>
              {name ? `${tenant.email} · ` : ""}
              joined {fmtDate(tenant.created_at)} · {fmtRelative(tenant.created_at)}
            </p>
          </div>
          <span className={`ml-auto inline-flex shrink-0 items-center rounded-full px-3 py-1.5 text-[11px] font-bold uppercase tracking-wide ${stagePill}`}>
            {stageLabel}
          </span>
        </div>
        <p className="mt-3 max-w-[760px] text-[16px] font-medium leading-relaxed text-ink sm:text-[18px]">
          <b className="font-bold text-deep-violet">{displayName}</b> joined {fmtRelative(tenant.created_at)}
          {tenant.email_verified ? (
            ", verified"
          ) : (
            <>
              , <b className="font-bold text-amber-700">not verified</b>
            </>
          )}{" "}and{" "}
          {tenant.has_connection ? (
            <>connected <b className="font-bold text-deep-violet">{tenant.listing_name ?? "a listing"}</b></>
          ) : (
            "connected nothing yet"
          )}{" "}
          — {tenant.reviews.toLocaleString()} reviews, {tenant.posts.toLocaleString()} posts
          {usage && usage.totals.calls > 0 ? <>, {fmt(usage.totals.total_tokens)} AI tokens in {usage.days}d</> : null}.{" "}
          {stage < 3 ? (
            <span className="font-semibold text-amber-700">
              {stage === 1 ? "Next: verify the email — nothing can sync until then." : "Next: connect a listing — verified but idle."}
            </span>
          ) : tenant.last_synced_at ? (
            <span className="text-ink/60">Last sync {fmtRelative(tenant.last_synced_at)}.</span>
          ) : (
            <span className="text-ink/60">Connected but never synced — check the listing.</span>
          )}
        </p>
      </div>

      {/* ── dossier band ───────────────────────────────────── */}
      <section
        aria-labelledby="dossier-heading"
        className="admin-rise overflow-hidden rounded-[2px] bg-deep-violet p-5 sm:p-6"
        style={{ animationDelay: "140ms" }}
      >
        <h2 id="dossier-heading" className="text-[11px] font-bold uppercase tracking-[0.16em] text-white/40">
          Dossier · recent sample
        </h2>
        <dl className="mt-4 grid grid-cols-2 gap-x-6 gap-y-5 lg:grid-cols-4 lg:divide-x lg:divide-white/10">
          <div className="lg:pl-6 lg:first:pl-0">
            <dt className="text-[11px] font-bold uppercase tracking-[0.14em] text-white/40">Reviews indexed</dt>
            <dd className="mt-1 text-[40px] font-bold tabular-nums leading-none text-white sm:text-[46px]">
              {tenant.reviews.toLocaleString()}
            </dd>
            <dd className="mt-1.5 text-[11px] text-white/45">
              {tenant.listing_name ? <>from {tenant.listing_name}</> : "no listing connected"}
            </dd>
          </div>
          <div className="lg:pl-6">
            <dt className="text-[11px] font-bold uppercase tracking-[0.14em] text-white/40">Avg rating</dt>
            <dd className="mt-1 text-[40px] font-bold tabular-nums leading-none text-white sm:text-[46px]">
              {reviewCount > 0 ? avgRating.toFixed(1) : "—"}
              {reviewCount > 0 && <span className="text-[20px] text-white/40"> / 5</span>}
            </dd>
            <dd className="mt-1.5 text-[11px] text-white/45">
              {reviewCount > 0 ? `across ${reviewCount} recent reviews` : "no reviews to score"}
            </dd>
          </div>
          <div className="lg:pl-6">
            <dt className="text-[11px] font-bold uppercase tracking-[0.14em] text-white/40">Reply rate</dt>
            <dd className="mt-1 text-[40px] font-bold tabular-nums leading-none text-white sm:text-[46px]">
              {reviewCount > 0 ? `${replyRate}%` : "—"}
            </dd>
            <dd className="mt-1.5 text-[11px] text-white/45">
              {reviewCount > 0 ? `${repliedCount} of ${reviewCount} recent answered` : "nothing to answer yet"}
            </dd>
          </div>
          <div className="lg:pl-6">
            <dt className="text-[11px] font-bold uppercase tracking-[0.14em] text-white/40">Posts</dt>
            <dd className="mt-1 text-[40px] font-bold tabular-nums leading-none text-white sm:text-[46px]">
              {tenant.posts.toLocaleString()}
            </dd>
            <dd className="mt-1.5 text-[11px] text-white/45">
              {tenant.recent_posts.length > 0
                ? `${publishedRecent} of ${tenant.recent_posts.length} recent published`
                : `${tenant.databanks} knowledge banks`}
            </dd>
          </div>
        </dl>
      </section>

      {/* ── AI usage ───────────────────────────────────────── */}
      <section
        aria-labelledby="usage-heading"
        className="admin-rise panel p-4 sm:p-5"
        style={{ animationDelay: "210ms" }}
      >
        <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
          <div>
            <h2 id="usage-heading" className="text-[11px] font-bold uppercase tracking-[0.16em] text-ink/40">
              AI usage · this tenant
            </h2>
            <p className="mt-1.5 text-[13px] font-medium leading-relaxed text-ink/60">
              {usage && usage.totals.calls > 0 ? (
                <>
                  <b className="font-bold text-deep-violet">{fmt(usage.totals.total_tokens)} tokens</b> across{" "}
                  <b className="font-bold text-ink">{usage.totals.calls.toLocaleString()} calls</b> in {usage.days}d
                  {growth !== null && growth !== 0 ? (
                    <> — <span className={growth > 0 ? "font-bold text-emerald-600" : "font-bold text-red-600"}>{growth > 0 ? "↗" : "↘"} {Math.abs(growth)}%</span> second half vs first</>
                  ) : null}
                  . Avg latency {fmtMs(usage.totals.avg_latency_ms)}
                  {usage.totals.avg_latency_ms > 3000 ? " — slow, check the provider." : "."}
                </>
              ) : (
                "Tokens, calls and models for this tenant only — spot power use, stalls, and cost."
              )}
            </p>
          </div>
          <div className="flex shrink-0 items-center gap-1.5 rounded-[2px] bg-ink/[0.04] p-1" role="group" aria-label="Usage window">
            {[7, 30, 90].map((d) => (
              <button
                key={d}
                onClick={() => setUsageDays(d)}
                aria-pressed={usageDays === d}
                className={`rounded-[2px] px-3 py-1 text-[11px] font-bold transition ${usageDays === d ? "bg-deep-violet text-white" : `text-ink/50 hover:bg-[var(--ui-surface)] hover:text-ink ${FOCUS_RING}`}`}
              >
                {d}d
              </button>
            ))}
          </div>
        </div>

        {usageLoading ? (
          <div className="mt-4 grid gap-2.5 sm:grid-cols-4" aria-hidden aria-label="Loading usage">
            {[1, 2, 3, 4].map((i) => <div key={i} className="h-20 animate-pulse rounded-[2px] bg-ink/[0.04]" />)}
          </div>
        ) : usage ? (
          <>
            {usageError && (
              <div className="mt-4 rounded-[2px] border border-amber-200 bg-amber-50 px-3 py-2.5 text-[11px] leading-relaxed text-amber-800">
                {usageError} <button onClick={retryUsage} className={`ml-1 font-bold underline ${FOCUS_RING}`}>Retry</button>
              </div>
            )}
            {usage.totals.calls === 0 ? (
              <div className="mt-4 rounded-[2px] border border-dashed border-[var(--ui-line-strong)] p-8 text-center">
                <p className="text-[13px] font-semibold text-ink/70">No AI usage in last {usage.days}d</p>
                <p className="mx-auto mt-1 max-w-[440px] text-[12px] leading-relaxed text-ink/45">
                  This tenant hasn’t triggered a single LLM call. Nudge them to try AI features, or check provider keys in{" "}
                  <Link href="/llms" className={`font-semibold text-deep-violet hover:underline ${FOCUS_RING}`}>LLMs</Link>.
                </p>
              </div>
            ) : (
              <>
                <dl className="mt-4 grid gap-2.5 sm:grid-cols-4">
                  {[
                    { label: "Total tokens", value: fmt(usage.totals.total_tokens), note: `${usage.totals.prompt_tokens.toLocaleString()} prompt · ${usage.totals.completion_tokens.toLocaleString()} completion` },
                    { label: "Calls", value: usage.totals.calls.toLocaleString(), note: `${fmt(usage.totals.total_tokens / Math.max(1, usage.totals.calls))}/call avg` },
                    { label: "Avg latency", value: fmtMs(usage.totals.avg_latency_ms), note: usage.totals.avg_latency_ms > 3000 ? "Slow — check provider" : usage.totals.avg_latency_ms > 1500 ? "Moderate" : "Fast" },
                    { label: "Momentum", value: growth === null ? "—" : `${growth >= 0 ? "↗" : "↘"} ${Math.abs(growth)}%`, note: `${usage.daily.length} active days` },
                  ].map((c) => (
                    <div key={c.label} className="rounded-[2px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3.5 py-3">
                      <dt className="text-[10px] font-bold uppercase tracking-[0.12em] text-ink/40">{c.label}</dt>
                      <dd className="mt-1 text-[18px] font-bold leading-none tabular-nums text-ink">{c.value}</dd>
                      <dd className="mt-1 text-[11px] text-ink/45">{c.note}</dd>
                    </div>
                  ))}
                </dl>

                <div className="mt-4 grid gap-4 lg:grid-cols-5">
                  <div className="rounded-[2px] border border-[var(--ui-line)] p-3.5 lg:col-span-3">
                    <p className="text-[11px] font-bold uppercase tracking-wide text-ink/50">Daily tokens · {usage.days}d</p>
                    {usage.daily.length === 0 ? (
                      <p className="mt-2 text-[11px] text-ink/40">No daily points.</p>
                    ) : (
                      <MiniArea points={usage.daily.map((d) => ({ x: d.day.slice(5), y: d.total_tokens }))} />
                    )}
                  </div>
                  <div className="space-y-3 lg:col-span-2">
                    <div className="rounded-[2px] border border-[var(--ui-line)] p-3.5">
                      <p className="text-[11px] font-bold uppercase tracking-wide text-ink/50">By model</p>
                      {usage.by_model.length === 0 ? (
                        <p className="mt-2 text-[11px] text-ink/40">No model breakdown.</p>
                      ) : (
                        <div className="mt-2 space-y-2">
                          {usage.by_model.slice(0, 5).map((m) => (
                            <div key={m.model}>
                              <div className="flex items-center justify-between gap-2 text-[11px]">
                                <span className="truncate font-semibold text-ink" title={m.model}>{m.model.split(":").pop()}</span>
                                <span className="shrink-0 tabular-nums text-ink/50">{fmt(m.total_tokens)} · {m.calls}</span>
                              </div>
                              <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-ink/[0.06]">
                                <div className="h-full rounded-full bg-deep-violet" style={{ width: `${Math.max(3, (m.total_tokens / maxModelTokens) * 100)}%` }} />
                              </div>
                            </div>
                          ))}
                          {usage.by_model.length > 5 && <p className="text-[11px] text-ink/30">+{usage.by_model.length - 5} more models</p>}
                        </div>
                      )}
                    </div>
                    <div className="rounded-[2px] border border-violet-100 bg-violet-50 p-3.5">
                      <p className="text-[11px] font-bold uppercase tracking-wide text-violet-800">By purpose</p>
                      {usage.by_purpose.length === 0 ? (
                        <p className="mt-1 text-[11px] text-ink/40">No purpose tagged.</p>
                      ) : (
                        <div className="mt-2 flex flex-wrap gap-1.5">
                          {usage.by_purpose.slice(0, 6).map((p) => (
                            <span key={p.purpose} className="inline-flex items-center gap-1.5 rounded-full bg-[var(--ui-surface)] px-2.5 py-1 text-[11px] font-semibold text-ink ring-1 ring-violet-200">
                              {p.purpose} <span className="rounded-full bg-violet-500 px-1.5 py-0.5 text-[10px] font-bold tabular-nums text-white">{fmt(p.total_tokens)}</span>
                            </span>
                          ))}
                        </div>
                      )}
                      <Link href="/usage" className={`mt-3 inline-flex text-[11px] font-semibold text-deep-violet hover:underline ${FOCUS_RING}`}>Open global usage →</Link>
                    </div>
                  </div>
                </div>
              </>
            )}
          </>
        ) : usageError ? (
          <div className="mt-4 rounded-[2px] border border-amber-200 bg-amber-50 px-3 py-3 text-[12px] leading-relaxed text-amber-800">
            {usageError}{" "}
            <button onClick={retryUsage} className={`font-bold underline ${FOCUS_RING}`}>Retry</button>
            <span className="ml-1 text-amber-700/70">· Restart the API to enable full per-tenant history if needed.</span>
          </div>
        ) : null}
      </section>

      {/* ── X (Twitter) usage metering & limits ───────────── */}
      <section aria-labelledby="x-usage-heading" className="admin-rise panel p-4 sm:p-5" style={{ animationDelay: "225ms" }}>
        <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
          <div>
            <h2 id="x-usage-heading" className="text-[11px] font-bold uppercase tracking-[0.16em] text-ink/40">
              X (Twitter) usage &amp; limits
            </h2>
            <p className="mt-1.5 text-[13px] font-medium leading-relaxed text-ink/60">
              X bills Sayvors per action. Each tenant has a monthly cap per
              action (plan default, your override, plus any bonus below).
              Blank limit = inherit the plan; bonus stacks on top and survives
              plan changes. Received events are billed by X on delivery, so
              they are counted but never blocked.
            </p>
          </div>
          <span className="shrink-0 rounded-full bg-deep-violet/10 px-2.5 py-1 text-[11px] font-bold tabular-nums text-deep-violet">
            {xUsage ? `$${xUsage.total_cost_usd.toFixed(2)} est. this month` : "—"}
          </span>
        </div>

        {xLoading ? (
          <div className="mt-4 grid gap-2.5" aria-hidden aria-label="Loading X usage">
            {[1, 2, 3].map((i) => <div key={i} className="h-12 animate-pulse rounded-[2px] bg-ink/[0.04]" />)}
          </div>
        ) : xError && !xUsage ? (
          <div className="mt-4 rounded-[2px] border border-amber-200 bg-amber-50 px-3 py-2.5 text-[12px] leading-relaxed text-amber-800">
            {xError} <button onClick={() => void loadXUsage()} className={`ml-1 font-bold underline ${FOCUS_RING}`}>Retry</button>
          </div>
        ) : xUsage ? (
          <>
            <div className="mt-4 overflow-x-auto">
              <table className="w-full min-w-[640px] text-left text-[12px]">
                <thead>
                  <tr className="text-[10px] font-bold uppercase tracking-[0.12em] text-ink/40">
                    <th className="pb-2 pr-3 font-bold">Action</th>
                    <th className="pb-2 pr-3 font-bold">Used</th>
                    <th className="pb-2 pr-3 font-bold">Effective limit</th>
                    <th className="pb-2 pr-3 font-bold">Tenant limit</th>
                    <th className="pb-2 pr-3 font-bold">Bonus actions</th>
                    <th className="pb-2 font-bold">Cost</th>
                  </tr>
                </thead>
                <tbody>
                  {xUsage.actions.map((a) => (
                    <tr key={a.key} className="border-t border-[var(--ui-line)] align-middle">
                      <td className="py-2 pr-3 font-semibold text-ink">
                        {a.label}
                        {!a.limited && <span className="ml-1.5 text-[10px] font-bold uppercase tracking-wide text-ink/35">counted only</span>}
                      </td>
                      <td className="py-2 pr-3 tabular-nums text-ink/70">{a.used.toLocaleString()}</td>
                      <td className="py-2 pr-3 tabular-nums text-ink/70">
                        {a.limit === null ? "Unlimited" : a.limit.toLocaleString()}
                        {a.bonus > 0 && <span className="text-ink/40"> (incl. +{a.bonus})</span>}
                      </td>
                      <td className="py-2 pr-3">
                        {a.limited ? (
                          <span className="flex items-center gap-1">
                            <input
                              aria-label={`Tenant limit for ${a.label}`}
                              inputMode="text"
                              placeholder={a.plan_limit === null ? "Unlimited" : String(a.plan_limit)}
                              value={xLimitDraft[a.key] ?? ""}
                              onChange={(e) => setXLimitDraft((prev) => ({ ...prev, [a.key]: e.target.value }))}
                              className="h-8 w-24 rounded-[2px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2 text-[12px] tabular-nums focus:border-deep-violet focus:outline-none"
                            />
                            <span className="flex gap-1">
                              {[10, 20].map((n) => (
                                <button
                                  key={n}
                                  type="button"
                                  onClick={() => setXBonusDraft((prev) => ({ ...prev, [a.key]: String((Number(prev[a.key] ?? a.bonus) || 0) + n) }))}
                                  className={`rounded-[2px] border border-[var(--ui-line-strong)] px-1.5 py-1 text-[10px] font-bold text-ink/60 transition hover:border-deep-violet hover:text-deep-violet ${FOCUS_RING}`}
                                  aria-label={`Add ${n} bonus ${a.label.toLowerCase()}`}
                                >
                                  +{n}
                                </button>
                              ))}
                            </span>
                          </span>
                        ) : (
                          <span className="text-ink/35">—</span>
                        )}
                      </td>
                      <td className="py-2 pr-3">
                        {a.limited ? (
                          <input
                            aria-label={`Bonus actions for ${a.label}`}
                            inputMode="numeric"
                            placeholder="0"
                            value={xBonusDraft[a.key] ?? ""}
                            onChange={(e) => setXBonusDraft((prev) => ({ ...prev, [a.key]: e.target.value }))}
                            className="h-8 w-20 rounded-[2px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2 text-[12px] tabular-nums focus:border-deep-violet focus:outline-none"
                          />
                        ) : (
                          <span className="text-ink/35">—</span>
                        )}
                      </td>
                      <td className="py-2 tabular-nums text-ink/70">${a.cost_usd.toFixed(2)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {xError && (
              <div className="mt-3 rounded-[2px] border border-red-200 bg-red-50 px-3 py-2.5 text-[12px] leading-relaxed text-red-800">{xError}</div>
            )}
            {xMsg && (
              <div className="mt-3 rounded-[2px] border border-emerald-200 bg-emerald-50 px-3 py-2.5 text-[12px] leading-relaxed text-emerald-800">{xMsg}</div>
            )}
            <div className="mt-4 flex items-center gap-2">
              <button
                onClick={() => void saveXLimits()}
                disabled={xSaving}
                className={`rounded-[2px] bg-deep-violet px-4 py-2 text-[12px] font-bold text-white transition hover:bg-deep-violet/90 disabled:opacity-50 ${FOCUS_RING}`}
              >
                {xSaving ? "Saving…" : "Save X limits"}
              </button>
              <p className="text-[11px] text-ink/45">
                Type a number for an absolute monthly cap, “unlimited” for no cap, or clear the field to inherit the plan ({xUsage.plan_name ?? "—"}).
              </p>
            </div>
          </>
        ) : null}
      </section>

      {/* ── billing / AI credit ledger ────────────────────── */}
      <section id="billing" aria-labelledby="billing-heading" className="admin-rise panel p-4 sm:p-5" style={{ animationDelay: "240ms" }}>
        <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
          <div>
            <h2 id="billing-heading" className="text-[11px] font-bold uppercase tracking-[0.16em] text-ink/40">
              Billing · AI credit ledger
            </h2>
            <p className="mt-1.5 text-[13px] font-medium leading-relaxed text-ink/60">
              Postgres is the source of truth. Available is what the tenant can spend now; held is reserved by in-flight calls.
            </p>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            <button onClick={reloadBilling} className={`rounded-[2px] border border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-3 py-1.5 text-[11px] font-semibold text-ink/60 transition hover:border-deep-violet hover:text-deep-violet ${FOCUS_RING}`}>
              Refresh
            </button>
          </div>
        </div>

        {billingLoading ? (
          <div className="mt-4 grid gap-2.5 sm:grid-cols-4" aria-hidden aria-label="Loading billing">
            {[1, 2, 3, 4].map((i) => <div key={i} className="h-20 animate-pulse rounded-[2px] bg-ink/[0.04]" />)}
          </div>
        ) : billingError ? (
          <div className="mt-4 rounded-[2px] border border-amber-200 bg-amber-50 px-3 py-2.5 text-[12px] leading-relaxed text-amber-800">
            {billingError} <button onClick={reloadBilling} className={`ml-1 font-bold underline ${FOCUS_RING}`}>Retry</button>
          </div>
        ) : billing ? (
          <>
            <div className="mt-4 grid gap-2.5 sm:grid-cols-4">
              {[
                { label: "Available", value: fmtCents(billing.balance_cents), note: billing.status === "debt" ? "In debt — top up required" : billing.status === "empty" ? "No credit left" : billing.status === "low" ? "Running low" : "Ready to spend", tone: billing.balance_cents < 0 ? "text-red-600" : "text-ink" },
                { label: "Held in flight", value: billing.held_cents > 0 ? fmtCents(billing.held_cents) : "—", note: `${billing.holds.length} pending hold${billing.holds.length === 1 ? "" : "s"}`, tone: "text-deep-violet" },
                { label: "Total committed", value: fmtCents(billing.total_cents), note: "Available + held", tone: "text-ink" },
              ].map((c) => (
                <div key={c.label} className="rounded-[2px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3.5 py-3">
                  <p className="text-[10px] font-bold uppercase tracking-[0.12em] text-ink/40">{c.label}</p>
                  <p className={`mt-1 text-[18px] font-bold leading-none tabular-nums ${c.tone}`}>{c.value}</p>
                  <p className="mt-1 text-[11px] text-ink/45">{c.note}</p>
                </div>
              ))}
              {/* Plan card — links to the dedicated subscription page. */}
              <Link
                href={`/tenants/${encodeURIComponent(id)}/subscription`}
                aria-label="Manage subscription for this tenant"
                className={`group rounded-[2px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3.5 py-3 text-left transition hover:border-deep-violet ${FOCUS_RING}`}
              >
                <span className="block text-[10px] font-bold uppercase tracking-[0.12em] text-ink/40">Plan</span>
                <span className="mt-1 block text-[18px] font-bold leading-none tabular-nums text-ink">
                  {entLoading ? "…" : ent ? ent.plan_name : "Unavailable"}
                </span>
                <span className="mt-1 block text-[11px] text-ink/45">
                  {ent?.subscription?.period_end
                    ? `term ends ${fmtDate(ent.subscription.period_end)}`
                    : entError
                      ? "Retry"
                      : "no paid term"}
                </span>
                <span className="mt-1.5 inline-flex items-center gap-1 text-[10.5px] font-semibold text-deep-violet opacity-0 transition group-hover:opacity-100">
                  Manage subscription <span aria-hidden>→</span>
                </span>
              </Link>
            </div>

            {/* manual credit top-up */}
            <div className="mt-4 rounded-[2px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3.5">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <p className="text-[11px] font-bold uppercase tracking-[0.12em] text-ink/50">
                    Add AI credit
                  </p>
                  <p className="mt-0.5 text-[11px] text-ink/45">
                    Top up this tenant without changing their plan. Every grant is a ledger row.
                  </p>
                </div>
                <span className="rounded-full bg-deep-violet/10 px-2.5 py-1 text-[11px] font-bold tabular-nums text-deep-violet">
                  {fmtCents(billing.balance_cents)} available
                </span>
              </div>

              <div className="mt-3 grid gap-2 sm:grid-cols-[150px_minmax(0,1fr)_auto]">
                <label className="block">
                  <span className="mb-1 block text-[9px] font-bold uppercase tracking-[0.1em] text-ink/40">Amount</span>
                  <div className="flex h-9 items-center rounded-[2px] border border-[var(--ui-line)] bg-white px-2.5 focus-within:border-deep-violet">
                    <span className="text-[12px] font-semibold text-ink/40">$</span>
                    <input
                      type="number"
                      min="0.01"
                      max="10000"
                      step="0.01"
                      value={creditAmount}
                      onChange={(event) => setCreditAmount(event.target.value)}
                      aria-label="Credit amount in dollars"
                      className="min-w-0 flex-1 bg-transparent px-1.5 text-[12px] font-semibold text-ink outline-none"
                    />
                  </div>
                </label>
                <label className="block">
                  <span className="mb-1 block text-[9px] font-bold uppercase tracking-[0.1em] text-ink/40">Note (optional)</span>
                  <input
                    value={creditNote}
                    onChange={(event) => setCreditNote(event.target.value)}
                    maxLength={500}
                    placeholder="Goodwill, enterprise allowance, promotion…"
                    className="h-9 w-full rounded-[2px] border border-[var(--ui-line)] bg-white px-2.5 text-[12px] text-ink outline-none focus:border-deep-violet"
                  />
                </label>
                <button
                  type="button"
                  onClick={() => void addCredit()}
                  disabled={creditBusy}
                  className={`h-9 self-end rounded-[2px] bg-deep-violet px-4 text-[11.5px] font-bold text-white transition hover:bg-deep-violet/90 disabled:opacity-50 ${FOCUS_RING}`}
                >
                  {creditBusy ? "Adding…" : "Add credit"}
                </button>
              </div>

              <div className="mt-2 flex flex-wrap items-center gap-1.5">
                {[10, 25, 50, 100, 500].map((amount) => (
                  <button
                    key={amount}
                    type="button"
                    onClick={() => setCreditAmount(String(amount))}
                    disabled={creditBusy}
                    className={`rounded-full border px-2.5 py-1 text-[10px] font-bold transition disabled:opacity-40 ${
                      creditAmount === String(amount)
                        ? "border-deep-violet bg-deep-violet/[0.08] text-deep-violet"
                        : "border-[var(--ui-line)] text-ink/50 hover:border-deep-violet/40 hover:text-deep-violet"
                    } ${FOCUS_RING}`}
                  >
                    ${amount}
                  </button>
                ))}
                <span className="ml-auto text-[10px] text-ink/35">Max $10,000 per grant · duplicate-safe</span>
              </div>

              {creditError && (
                <p role="alert" className="mt-2 rounded-[2px] border border-red-200 bg-red-50 px-3 py-2 text-[11px] font-medium text-red-700">
                  {creditError}
                </p>
              )}
              {creditMessage && (
                <p role="status" className="mt-2 rounded-[2px] border border-emerald-200 bg-emerald-50 px-3 py-2 text-[11px] font-medium text-emerald-800">
                  {creditMessage}
                </p>
              )}
            </div>

            {/* reconcile */}
            <div className="mt-4 rounded-[2px] border border-[var(--ui-line)] bg-ink/[0.02] p-3.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <p className="text-[11px] font-bold uppercase tracking-[0.12em] text-ink/50">Reconcile Redis mirror</p>
                  <p className="mt-0.5 text-[11px] text-ink/45">Preview by default. Apply overwrites Redis with the DB balance and writes an audit row only on drift.</p>
                </div>
                <div className="flex items-center gap-2">
                  <label className="flex items-center gap-1.5 text-[11px] font-semibold text-ink/60">
                    <input type="checkbox" checked={reconcileDry} onChange={(e) => setReconcileDry(e.target.checked)} className="h-3.5 w-3.5 rounded border-[var(--ui-line-strong)]" />
                    Dry run
                  </label>
                  <button
                    onClick={runReconcile}
                    disabled={reconciling}
                    className={`rounded-[2px] bg-deep-violet px-3 py-1.5 text-[11px] font-bold text-white transition hover:bg-deep-violet/90 disabled:opacity-50 ${FOCUS_RING}`}
                  >
                    {reconciling ? "Working…" : reconcileDry ? "Preview" : "Apply"}
                  </button>
                </div>
              </div>
              {reconcileError && (
                <div className="mt-3 rounded-[2px] border border-red-200 bg-red-50 px-3 py-2 text-[11px] leading-relaxed text-red-700">{reconcileError}</div>
              )}
              {reconcileResult && (
                <div className="mt-3 grid gap-2 sm:grid-cols-4">
                  {[
                    { label: "DB balance", value: fmtCents(reconcileResult.db_balance_cents) },
                    { label: "Redis mirror", value: reconcileResult.redis_balance_cents == null ? "missing" : fmtCents(reconcileResult.redis_balance_cents) },
                    { label: "Delta", value: reconcileResult.delta_cents == null ? "—" : fmtCents(reconcileResult.delta_cents) },
                    { label: "Result", value: reconcileResult.applied ? (reconcileResult.redis_synced ? "Synced" : "No drift") : "Preview only" },
                  ].map((c) => (
                    <div key={c.label} className="rounded-[2px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3 py-2">
                      <p className="text-[9px] font-bold uppercase tracking-[0.12em] text-ink/40">{c.label}</p>
                      <p className="mt-1 text-[13px] font-bold tabular-nums text-ink">{c.value}</p>
                    </div>
                  ))}
                  {reconcileResult.warning && <p className="col-span-full text-[11px] text-amber-700">{reconcileResult.warning}</p>}
                </div>
              )}
            </div>

            {/* pending holds */}
            {billing.holds.length > 0 && (
              <div className="mt-4">
                <p className="text-[11px] font-bold uppercase tracking-[0.12em] text-ink/50">Pending holds · {billing.holds.length}</p>
                <div className="mt-2 overflow-x-auto rounded-[2px] border border-[var(--ui-line)]">
                  <table className="w-full text-[11px]">
                    <thead className="bg-ink/[0.02] text-[10px] font-bold uppercase tracking-[0.12em] text-ink/45">
                      <tr>
                        <th className="px-3 py-2 text-left">Hold</th>
                        <th className="px-3 py-2 text-left">Model</th>
                        <th className="px-3 py-2 text-right">Reserved</th>
                        <th className="px-3 py-2 text-right">Expires</th>
                        <th className="px-3 py-2 text-left">Created</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[var(--ui-line)]">
                      {billing.holds.map((h) => (
                        <tr key={h.id}>
                          <td className="px-3 py-2 font-mono text-[10px] text-ink/50">{h.id.slice(0, 8)}…</td>
                          <td className="px-3 py-2 text-ink/70">{h.model_id ?? "—"}</td>
                          <td className="px-3 py-2 text-right tabular-nums font-semibold text-deep-violet">{fmtCents(h.reserved_cents)}</td>
                          <td className="px-3 py-2 text-right tabular-nums text-ink/50">{h.expires_at ? new Date(h.expires_at).toLocaleTimeString() : "—"}</td>
                          <td className="px-3 py-2 text-ink/45">{h.created_at ? new Date(h.created_at).toLocaleString() : "—"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}

            {/* ledger history */}
            <div className="mt-4">
              <p className="text-[11px] font-bold uppercase tracking-[0.12em] text-ink/50">Ledger history · {billing.ledger.length} rows</p>
              <div className="mt-2 overflow-x-auto rounded-[2px] border border-[var(--ui-line)]">
                <table className="w-full text-[11px]">
                  <thead className="bg-ink/[0.02] text-[10px] font-bold uppercase tracking-[0.12em] text-ink/45">
                    <tr>
                      <th className="px-3 py-2 text-left">When</th>
                      <th className="px-3 py-2 text-left">Kind</th>
                      <th className="px-3 py-2 text-left">Status</th>
                      <th className="px-3 py-2 text-left">Model</th>
                      <th className="px-3 py-2 text-right">Amount</th>
                      <th className="px-3 py-2 text-right">Reserved</th>
                      <th className="px-3 py-2 text-right">Balance after</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--ui-line)]">
                    {billing.ledger.map((e) => (
                      <tr key={e.id} className="transition hover:bg-ink/[0.02]">
                        <td className="px-3 py-2 tabular-nums text-ink/45">{e.created_at ? new Date(e.created_at).toLocaleString() : "—"}</td>
                        <td className="px-3 py-2">
                          <span className="rounded-full bg-ink/[0.06] px-2 py-0.5 text-[10px] font-bold uppercase text-ink/60">{e.kind}</span>
                        </td>
                        <td className="px-3 py-2">
                          <span className={`rounded-full px-2 py-0.5 text-[10px] font-bold uppercase ${e.status === "settled" ? "bg-emerald-50 text-emerald-700" : e.status === "pending" ? "bg-amber-50 text-amber-700" : e.status === "released" ? "bg-sky-50 text-sky-700" : e.status === "expired" ? "bg-red-50 text-red-700" : "bg-ink/[0.06] text-ink/50"}`}>
                            {e.status}
                          </span>
                        </td>
                        <td className="px-3 py-2 text-ink/60">{e.model_id ?? "—"}</td>
                        <td className={`px-3 py-2 text-right tabular-nums font-semibold ${e.amount_cents < 0 ? "text-red-600" : e.amount_cents > 0 ? "text-emerald-600" : "text-ink/40"}`}>
                          {e.amount_cents === 0 ? "—" : `${e.amount_cents > 0 ? "+" : ""}${fmtCents(e.amount_cents)}`}
                        </td>
                        <td className="px-3 py-2 text-right tabular-nums text-ink/50">{e.reserved_cents > 0 ? fmtCents(e.reserved_cents) : "—"}</td>
                        <td className="px-3 py-2 text-right tabular-nums text-ink/60">{e.balance_after_cents == null ? "—" : fmtCents(e.balance_after_cents)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </>
        ) : null}
      </section>

      {/* ── reviews + posts ──────────────────────────────── */}
      <div className="grid gap-4 lg:grid-cols-2">
        <section
          aria-labelledby="reviews-heading"
          className="admin-rise panel p-5"
          style={{ animationDelay: "280ms" }}
        >
          <div className="flex items-baseline justify-between gap-2">
            <h2 id="reviews-heading" className="text-[11px] font-bold uppercase tracking-[0.16em] text-ink/40">
              Recent reviews
            </h2>
            <p className="text-[11px] tabular-nums text-ink/45">
              {reviewCount > 0 ? (
                <>avg <b className="font-bold text-ink">{avgRating.toFixed(1)}★</b> · {replyRate}% replied — click a card to expand</>
              ) : (
                "nothing synced yet"
              )}
            </p>
          </div>
          {reviewCount === 0 ? (
            <div className="mt-4 rounded-[2px] border border-dashed border-[var(--ui-line-strong)] p-8 text-center">
              <p className="text-[13px] font-semibold text-ink/70">No reviews synced yet</p>
              <p className="mx-auto mt-1 max-w-[320px] text-[12px] leading-relaxed text-ink/45">
                Once the listing syncs, Google reviews land here with sentiment and reply status.
              </p>
            </div>
          ) : (
            <ul className="mt-4 space-y-3">
              {tenant.recent_reviews.map((r) => (
                <li key={r.id}>
                  <button
                    type="button"
                    onClick={() => setSelected(r)}
                    aria-label={`Open review by ${r.reviewer ?? "Google user"}, ${r.rating} stars`}
                    className={`group w-full rounded-[2px] bg-ink/[0.02] p-3.5 text-left ring-1 ring-[var(--ui-line)] transition hover:bg-[var(--ui-surface)] hover:ring-[var(--ui-line-strong)] ${FOCUS_RING}`}
                  >
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <Stars rating={r.rating} />
                        <span className="text-[12px] font-semibold text-ink group-hover:text-deep-violet">{r.reviewer ?? "Google user"}</span>
                        <span className="text-[11px] text-ink/40">{r.created_at ? fmtRelative(r.created_at) : ""}</span>
                      </div>
                      <div className="flex items-center gap-1.5">
                        <span className={`rounded-full px-2 py-1 text-[10px] font-bold uppercase tracking-wide ring-1 ${sentimentStyle(r.sentiment)}`}>{r.sentiment}</span>
                        {r.replied ? (
                          <span className="rounded-full bg-emerald-500 px-2 py-1 text-[10px] font-bold uppercase text-white">replied</span>
                        ) : (
                          <span className="rounded-full bg-[var(--ui-surface)] px-2 py-1 text-[10px] font-bold uppercase text-ink/40 ring-1 ring-[var(--ui-line)]">not replied</span>
                        )}
                      </div>
                    </div>
                    <p className="mt-2 line-clamp-2 text-[12px] leading-relaxed text-ink/65 group-hover:text-ink/80">
                      {r.text || <span className="italic text-ink/35">(star rating only — no text)</span>}
                    </p>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section
          aria-labelledby="posts-heading"
          className="admin-rise panel p-5"
          style={{ animationDelay: "340ms" }}
        >
          <div className="flex items-baseline justify-between gap-2">
            <h2 id="posts-heading" className="text-[11px] font-bold uppercase tracking-[0.16em] text-ink/40">
              Recent posts
            </h2>
            <p className="text-[11px] tabular-nums text-ink/45">
              {tenant.recent_posts.length > 0 ? `${publishedRecent} of ${tenant.recent_posts.length} published` : "nothing created yet"}
            </p>
          </div>
          {tenant.recent_posts.length === 0 ? (
            <div className="mt-4 rounded-[2px] border border-dashed border-[var(--ui-line-strong)] p-8 text-center">
              <p className="text-[13px] font-semibold text-ink/70">No posts yet</p>
              <p className="mx-auto mt-1 max-w-[320px] text-[12px] leading-relaxed text-ink/45">
                The composer is idle — {tenant.has_connection ? "the listing is connected, posts should follow." : "connect a listing first."}
              </p>
            </div>
          ) : (
            <ul className="mt-4 space-y-2.5">
              {tenant.recent_posts.map((p) => (
                <li key={p.id} className="flex items-center gap-3 rounded-[2px] bg-ink/[0.02] p-3.5 ring-1 ring-[var(--ui-line)]">
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-[13px] font-semibold leading-none text-ink" title={p.title || "(untitled)"}>
                      {p.title || <span className="italic text-ink/40">(untitled)</span>}
                    </p>
                    <p className="mt-1.5 text-[11px] tabular-nums text-ink/40" title={p.created_at ? fmtDateTime(p.created_at) : ""}>
                      {p.created_at ? `${fmtDate(p.created_at)} · ${fmtRelative(p.created_at)}` : "—"}
                    </p>
                  </div>
                  <span className={`shrink-0 rounded-full px-2.5 py-1 text-[10px] font-bold uppercase tracking-wide ${statusStyle(p.status)}`}>{p.status}</span>
                </li>
              ))}
            </ul>
          )}
          <dl className="mt-4 grid grid-cols-3 gap-2 rounded-[2px] bg-ink/[0.02] p-2.5 text-center ring-1 ring-[var(--ui-line)]">
            {[
              { label: "reviews", value: tenant.reviews.toLocaleString() },
              { label: "posts", value: tenant.posts.toLocaleString() },
              { label: "banks", value: tenant.databanks.toLocaleString() },
            ].map((s) => (
              <div key={s.label}>
                <dd className="text-[15px] font-bold tabular-nums text-ink">{s.value}</dd>
                <dt className="text-[10px] font-bold uppercase tracking-widest text-ink/40">{s.label}</dt>
              </div>
            ))}
          </dl>
        </section>

        {/* ── Meta delivery reconciliation ─────────────────── */}
        <section
          aria-labelledby="delivery-heading"
          className="admin-rise panel p-4 sm:p-5"
          style={{ animationDelay: "320ms" }}
        >
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <h2 id="delivery-heading" className="text-[11px] font-bold uppercase tracking-[0.16em] text-ink/40">
                Meta delivery · WhatsApp / Instagram / Facebook
              </h2>
              <p className="mt-1.5 text-[13px] font-medium leading-relaxed text-ink/60">
                What Meta actually confirmed through webhooks, next to the rows we hold.
              </p>
            </div>
            <div className="flex shrink-0 items-center gap-1.5">
              {[7, 30, 90].map((d) => (
                <button
                  key={d}
                  onClick={() => setDeliveryDays(d)}
                  className={`rounded-[2px] px-2.5 py-1.5 text-[11px] font-semibold transition ${
                    deliveryDays === d
                      ? "bg-deep-violet text-white"
                      : "border border-[var(--ui-line-strong)] bg-[var(--ui-surface)] text-ink/60 hover:border-deep-violet hover:text-deep-violet"
                  } ${FOCUS_RING}`}
                >
                  {d}d
                </button>
              ))}
            </div>
          </div>

          {deliveryLoading ? (
            <div className="mt-4 grid gap-2.5 sm:grid-cols-5" aria-hidden>
              {[1, 2, 3, 4, 5].map((i) => <div key={i} className="h-16 animate-pulse rounded-[2px] bg-ink/[0.04]" />)}
            </div>
          ) : deliveryError ? (
            <div className="mt-4 rounded-[2px] border border-amber-200 bg-amber-50 px-3 py-2.5 text-[12px] leading-relaxed text-amber-800">
              {deliveryError}
            </div>
          ) : delivery ? (
            <>
              <div className="mt-4 grid gap-2.5 sm:grid-cols-3 lg:grid-cols-5">
                {[
                  { label: "Outbound", value: delivery.totals.outbound, note: `${delivery.totals.outbound_with_id} reached Meta` },
                  { label: "Delivered / read", value: delivery.totals.delivered + delivery.totals.read, note: delivery.totals.delivery_rate_pct == null ? "no send confirmed" : `${delivery.totals.delivery_rate_pct}% of sent` },
                  { label: "Read", value: delivery.totals.read, note: "provider read receipt" },
                  { label: "Failed", value: delivery.totals.failed, note: "Meta rejected or failed" },
                  { label: "No wamid", value: delivery.totals.outbound_without_id, note: "never reached Meta" },
                ].map((card) => (
                  <div key={card.label} className="rounded-[2px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3 py-2.5">
                    <p className="text-[9.5px] font-bold uppercase tracking-[0.12em] text-ink/40">{card.label}</p>
                    <p className="mt-1 text-[17px] font-bold leading-none tabular-nums text-ink">{fmt(card.value)}</p>
                    <p className="mt-1 text-[10.5px] leading-snug text-ink/45">{card.note}</p>
                  </div>
                ))}
              </div>

              {delivery.by_channel.length > 0 ? (
                <div className="mt-4 overflow-x-auto rounded-[2px] border border-[var(--ui-line)]">
                  <table className="w-full min-w-[620px] border-collapse text-[11.5px]">
                    <thead>
                      <tr className="bg-[var(--ui-surface)] text-left text-[9.5px] font-bold uppercase tracking-[0.1em] text-ink/40">
                        <th className="px-3 py-2">Channel</th>
                        <th className="px-3 py-2 text-right">Inbound</th>
                        <th className="px-3 py-2 text-right">Outbound</th>
                        <th className="px-3 py-2 text-right">Delivered</th>
                        <th className="px-3 py-2 text-right">Read</th>
                        <th className="px-3 py-2 text-right">Failed</th>
                        <th className="px-3 py-2 text-right">No wamid</th>
                        <th className="px-3 py-2 text-right">Rate</th>
                      </tr>
                    </thead>
                    <tbody>
                      {delivery.by_channel.map((row) => (
                        <tr key={row.channel_id} className="border-t border-[var(--ui-line)]">
                          <td className="px-3 py-2">
                            <span className="font-semibold text-ink">{row.name}</span>
                            <span className="ml-1.5 text-[10px] uppercase tracking-wide text-ink/40">{row.platform}</span>
                          </td>
                          <td className="px-3 py-2 text-right tabular-nums text-ink/70">{fmt(row.inbound)}</td>
                          <td className="px-3 py-2 text-right tabular-nums text-ink/70">{fmt(row.outbound)}</td>
                          <td className="px-3 py-2 text-right tabular-nums text-ink/70">{fmt(row.delivered + row.read)}</td>
                          <td className="px-3 py-2 text-right tabular-nums text-ink/70">{fmt(row.read)}</td>
                          <td className={`px-3 py-2 text-right tabular-nums ${row.failed ? "font-semibold text-red-600" : "text-ink/70"}`}>{fmt(row.failed)}</td>
                          <td className={`px-3 py-2 text-right tabular-nums ${row.outbound_without_id ? "font-semibold text-amber-700" : "text-ink/70"}`}>{fmt(row.outbound_without_id)}</td>
                          <td className="px-3 py-2 text-right tabular-nums text-ink/70">
                            {row.delivery_rate_pct == null ? "—" : `${row.delivery_rate_pct}%`}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <p className="mt-4 rounded-[2px] border border-dashed border-[var(--ui-line-strong)] p-6 text-center text-[12px] text-ink/45">
                  No Meta channels are connected for this tenant.
                </p>
              )}

              {delivery.daily.length > 0 && (
                <details className="mt-3 rounded-[2px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3 py-2">
                  <summary className="cursor-pointer text-[11.5px] font-semibold text-ink/60">
                    Daily breakdown · last {Math.min(14, delivery.daily.length)} days
                  </summary>
                  <div className="mt-2 overflow-x-auto">
                    <table className="w-full min-w-[520px] border-collapse text-[11px]">
                      <thead>
                        <tr className="text-left text-[9.5px] font-bold uppercase tracking-[0.1em] text-ink/40">
                          <th className="py-1.5 pr-3">Day</th>
                          <th className="px-2 py-1.5 text-right">Inbound</th>
                          <th className="px-2 py-1.5 text-right">Outbound</th>
                          <th className="px-2 py-1.5 text-right">Delivered</th>
                          <th className="px-2 py-1.5 text-right">Read</th>
                          <th className="px-2 py-1.5 text-right">Failed</th>
                        </tr>
                      </thead>
                      <tbody>
                        {delivery.daily.slice(-14).map((row) => (
                          <tr key={row.day} className="border-t border-[var(--ui-line)]">
                            <td className="py-1.5 pr-3 tabular-nums text-ink/70">{row.day}</td>
                            <td className="px-2 py-1.5 text-right tabular-nums text-ink/70">{fmt(row.inbound)}</td>
                            <td className="px-2 py-1.5 text-right tabular-nums text-ink/70">{fmt(row.outbound)}</td>
                            <td className="px-2 py-1.5 text-right tabular-nums text-ink/70">{fmt(row.delivered + row.read)}</td>
                            <td className="px-2 py-1.5 text-right tabular-nums text-ink/70">{fmt(row.read)}</td>
                            <td className={`px-2 py-1.5 text-right tabular-nums ${row.failed ? "font-semibold text-red-600" : "text-ink/70"}`}>{fmt(row.failed)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </details>
              )}

              <ul className="mt-3 space-y-1 text-[10.5px] leading-relaxed text-ink/40">
                {delivery.notes.map((note) => <li key={note}>· {note}</li>)}
              </ul>
            </>
          ) : null}
        </section>

        {/* ── workspace lifecycle: suspend / export / purge ─── */}
        <section
          aria-labelledby="controls-heading"
          className="admin-rise panel p-4 sm:p-5"
          style={{ animationDelay: "380ms" }}
        >
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <h2 id="controls-heading" className="text-[11px] font-bold uppercase tracking-[0.16em] text-ink/40">
                Workspace controls
              </h2>
              <p className="mt-1.5 text-[13px] font-medium leading-relaxed text-ink/60">
                Suspend blocks every member without deleting anything. Export first; deletion is permanent.
              </p>
            </div>
            <span
              className={`rounded-full px-2.5 py-1 text-[10px] font-bold uppercase tracking-wide ${
                tenant.suspended_at
                  ? "bg-red-100 text-red-700"
                  : "bg-emerald-100 text-emerald-700"
              }`}
            >
              {tenant.suspended_at ? "Suspended" : "Active"}
            </span>
          </div>

          {tenant.suspended_at && (
            <p className="mt-3 rounded-[2px] border border-red-200 bg-red-50 px-3 py-2.5 text-[12px] leading-relaxed text-red-800">
              Suspended {fmtDateTime(tenant.suspended_at)}
              {tenant.suspension_reason ? ` — ${tenant.suspension_reason}` : ""}
            </p>
          )}

          {(lifecycleError || lifecycleNotice) && (
            <p
              role="status"
              className={`mt-3 rounded-[2px] px-3 py-2.5 text-[12px] leading-relaxed ${
                lifecycleError
                  ? "border border-amber-200 bg-amber-50 text-amber-800"
                  : "border border-emerald-200 bg-emerald-50 text-emerald-800"
              }`}
            >
              {lifecycleError ?? lifecycleNotice}
            </p>
          )}

          <div className="mt-4 grid gap-3 lg:grid-cols-2">
            {/* suspend / reactivate */}
            <div className="rounded-[2px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3.5">
              <p className="text-[11px] font-bold uppercase tracking-[0.12em] text-ink/50">
                {tenant.suspended_at ? "Reactivate access" : "Suspend workspace"}
              </p>
              <p className="mt-0.5 text-[11px] leading-relaxed text-ink/45">
                {tenant.suspended_at
                  ? "Clears the block. Members sign in again with their existing accounts."
                  : "Signs out every session and rejects new logins until reactivated."}
              </p>
              {tenant.suspended_at ? (
                <button
                  type="button"
                  onClick={handleReactivate}
                  disabled={lifecycleBusy !== null}
                  className={`mt-3 rounded-[2px] bg-emerald-600 px-3 py-2 text-[11.5px] font-bold text-white transition hover:bg-emerald-700 disabled:opacity-50 ${FOCUS_RING}`}
                >
                  {lifecycleBusy === "reactivate" ? "Reactivating…" : "Reactivate workspace"}
                </button>
              ) : (
                <div className="mt-3 space-y-2">
                  <input
                    value={suspendReason}
                    onChange={(event) => setSuspendReason(event.target.value)}
                    maxLength={300}
                    placeholder="Reason shown to the tenant (optional)"
                    aria-label="Suspension reason"
                    className="h-9 w-full rounded-[2px] border border-[var(--ui-line)] bg-white px-2.5 text-[12px] text-ink outline-none focus:border-deep-violet"
                  />
                  <button
                    type="button"
                    onClick={handleSuspend}
                    disabled={lifecycleBusy !== null}
                    className={`rounded-[2px] bg-red-600 px-3 py-2 text-[11.5px] font-bold text-white transition hover:bg-red-700 disabled:opacity-50 ${FOCUS_RING}`}
                  >
                    {lifecycleBusy === "suspend" ? "Suspending…" : "Suspend workspace"}
                  </button>
                </div>
              )}
            </div>

            {/* export */}
            <div className="rounded-[2px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3.5">
              <p className="text-[11px] font-bold uppercase tracking-[0.12em] text-ink/50">
                Export tenant data
              </p>
              <p className="mt-0.5 text-[11px] leading-relaxed text-ink/45">
                One JSON file with every tenant-scoped row. Run this before any deletion.
              </p>
              <button
                type="button"
                onClick={handleExport}
                disabled={lifecycleBusy !== null}
                className={`mt-3 rounded-[2px] border border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-3 py-2 text-[11.5px] font-semibold text-ink/70 transition hover:border-deep-violet hover:text-deep-violet disabled:opacity-50 ${FOCUS_RING}`}
              >
                {lifecycleBusy === "export" ? "Preparing export…" : "Download JSON export"}
              </button>
            </div>
          </div>

          {/* danger zone */}
          <div className="mt-3 rounded-[2px] border border-red-200 bg-red-50/60 p-3.5">
            <p className="text-[11px] font-bold uppercase tracking-[0.12em] text-red-700">
              Danger zone
            </p>
            <p className="mt-0.5 text-[11px] leading-relaxed text-red-800/80">
              Permanently deletes this workspace and all of its data. There is no undo and no backup
              inside the app — export first.
            </p>
            <button
              type="button"
              onClick={() => {
                setPurgeConfirm("");
                setLifecycleError(null);
                setPurgeOpen(true);
              }}
              className={`mt-3 rounded-[2px] border border-red-300 bg-white px-3 py-2 text-[11.5px] font-bold text-red-700 transition hover:bg-red-600 hover:text-white ${FOCUS_RING}`}
            >
              Delete workspace permanently
            </button>
          </div>
        </section>
      </div>

      {/* ── purge confirmation modal ─────────────────────── */}
      {purgeOpen && tenant && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
          <button
            type="button"
            aria-label="Cancel deletion"
            onClick={() => setPurgeOpen(false)}
            className={`absolute inset-0 bg-[var(--ui-scrim)] ${FOCUS_RING}`}
          />
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="purge-modal-title"
            className="panel relative w-full max-w-[460px] bg-[var(--ui-surface-solid)] p-5"
          >
            <h2 id="purge-modal-title" className="text-[15px] font-bold text-red-700">
              Delete this workspace permanently
            </h2>
            <p className="mt-2 text-[12px] leading-relaxed text-ink/60">
              Every channel, message, review, reply, post, media file, ledger row and team member
              for <span className="font-semibold text-ink">{tenant.email}</span> will be removed.
              This cannot be undone.
            </p>
            <p className="mt-3 rounded-[2px] border border-amber-200 bg-amber-50 px-3 py-2 text-[11.5px] leading-relaxed text-amber-800">
              Type the tenant email to confirm: <span className="font-bold">{tenant.email}</span>
            </p>
            <input
              value={purgeConfirm}
              onChange={(event) => setPurgeConfirm(event.target.value)}
              autoComplete="off"
              spellCheck={false}
              aria-label="Type the tenant email to confirm deletion"
              placeholder={tenant.email}
              className="mt-3 h-10 w-full rounded-[2px] border border-[var(--ui-line-strong)] bg-white px-3 text-[12.5px] text-ink outline-none focus:border-red-500"
            />
            {lifecycleError && (
              <p role="alert" className="mt-2 text-[11.5px] font-semibold text-red-700">
                {lifecycleError}
              </p>
            )}
            <div className="mt-4 flex flex-wrap items-center justify-end gap-2">
              <button
                type="button"
                onClick={() => setPurgeOpen(false)}
                className={`rounded-[2px] border border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-3 py-2 text-[11.5px] font-semibold text-ink/60 transition hover:border-deep-violet hover:text-deep-violet ${FOCUS_RING}`}
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={handlePurge}
                disabled={
                  lifecycleBusy !== null ||
                  purgeConfirm.trim().toLowerCase() !== tenant.email.trim().toLowerCase()
                }
                className={`rounded-[2px] bg-red-600 px-3 py-2 text-[11.5px] font-bold text-white transition hover:bg-red-700 disabled:cursor-not-allowed disabled:opacity-40 ${FOCUS_RING}`}
              >
                {lifecycleBusy === "purge" ? "Deleting…" : "Delete permanently"}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* ── plan features modal ──────────────────────────── */}
      {planOpen && ent && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
          <button
            type="button"
            aria-label="Close feature settings"
            onClick={() => setPlanOpen(false)}
            className={`absolute inset-0 bg-[var(--ui-scrim)] ${FOCUS_RING}`}
          />
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="plan-modal-title"
            className="panel relative flex max-h-[85vh] w-full max-w-[620px] flex-col overflow-hidden bg-[var(--ui-surface-solid)]"
          >
            <div className="flex items-start justify-between gap-3 border-b border-[var(--ui-line)] px-5 py-4">
              <div>
                <h2 id="plan-modal-title" className="text-[13px] font-bold text-ink">Plan features</h2>
                <p className="mt-1 text-[11px] leading-relaxed text-ink/50">
                  Baseline: <span className="font-semibold text-ink/70">{ent.plan_name}</span>. A tick here applies to this
                  tenant only — the plan stays untouched for everybody else.
                </p>
              </div>
              <button
                onClick={() => setPlanOpen(false)}
                className={`shrink-0 rounded-[2px] border border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-3 py-1.5 text-[11px] font-semibold text-ink/60 transition hover:border-deep-violet hover:text-deep-violet ${FOCUS_RING}`}
              >
                Close
              </button>
            </div>

            <div className="min-h-0 flex-1 overflow-auto px-5 py-4">
              {/* Direct plan switch — no tenant request involved */}
              <div className="mb-5 rounded-[2px] border border-[var(--ui-line-strong)] p-4">
                <p className="text-[12px] font-bold text-ink">Switch plan</p>
                <p className="mt-0.5 text-[11px] leading-relaxed text-ink/50">
                  Change this tenant&apos;s plan directly (same action as approving a plan request).
                  Current: <span className="font-semibold text-ink/70">{ent.plan_name}</span>.
                  {targetPlan && targetPlan.included_credit_cents > 0 && (
                    <span className="mt-1 block font-semibold text-deep-violet">
                      Included credit on plan change: {fmtCents(targetPlan.included_credit_cents)}
                    </span>
                  )}
                </p>
                <div className="mt-3 grid gap-2 sm:grid-cols-[minmax(0,1fr)_auto]">
                  <select
                    aria-label="Target plan"
                    value={planSlugDraft}
                    onChange={(e) => { setPlanSlugDraft(e.target.value); setSwitchMsg(null); planSwitchKeyRef.current = ""; }}
                    className="h-9 rounded-[2px] border border-[var(--ui-line)] bg-white px-2.5 text-[12px] text-ink outline-none focus:border-deep-violet"
                  >
                    <option value="" disabled>Select plan…</option>
                    {planPlans.map((p) => (
                      <option key={p.slug} value={p.slug}>{p.name}</option>
                    ))}
                  </select>
                  <button
                    onClick={() => void applyPlanSwitch()}
                    disabled={switching || !planSlugDraft || planSlugDraft === ent.plan_slug}
                    className={`rounded-[2px] bg-ink px-3 py-2 text-[11.5px] font-bold text-white transition hover:bg-ink/85 disabled:opacity-40 ${FOCUS_RING}`}
                  >
                    {switching ? "Switching…" : "Apply"}
                  </button>
                </div>
                {switchMsg && (
                  <p role="status" className="mt-2 rounded-[2px] border border-emerald-200 bg-emerald-50 px-3 py-2 text-[11px] font-medium text-emerald-800">
                    {switchMsg}
                  </p>
                )}
              </div>

              {/* Paid term: the wire-transfer path. The admin records the money
                  received and the months it covers; period_end enforces it. */}
              <div className="mb-5 rounded-[2px] border border-[var(--ui-line-strong)] p-4">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div>
                    <p className="text-[12px] font-bold text-ink">Paid term (wire transfer)</p>
                    <p className="mt-0.5 text-[11px] leading-relaxed text-ink/50">
                      {ent.subscription?.period_end ? (
                        <>
                          Current term ends <strong className="text-ink/70">{fmtDate(ent.subscription.period_end)}</strong>
                          {" · "}{ent.subscription.interval_months ?? "?"} months
                          {" · "}{fmtCents(ent.subscription.paid_amount_cents)} prepaid
                          {" · "}<span className="font-semibold uppercase">{ent.subscription.status}</span>
                        </>
                      ) : (
                        "No paid term recorded yet. Assign one after the transfer arrives."
                      )}
                    </p>
                  </div>
                  {ent.subscription && (
                    <div className="flex flex-wrap gap-1">
                      <button type="button" onClick={() => void changeSubStatus("active")} disabled={termBusy} className={`rounded-[2px] border border-[var(--ui-line)] px-2 py-1 text-[10.5px] font-semibold text-ink/70 disabled:opacity-40 ${FOCUS_RING}`}>Reactivate</button>
                      <button type="button" onClick={() => void changeSubStatus("canceled")} disabled={termBusy} className={`rounded-[2px] border border-[var(--ui-line)] px-2 py-1 text-[10.5px] font-semibold text-ink/70 disabled:opacity-40 ${FOCUS_RING}`}>Cancel at end</button>
                      <button type="button" onClick={() => void changeSubStatus("expired")} disabled={termBusy} className={`rounded-[2px] border border-red-200 px-2 py-1 text-[10.5px] font-semibold text-red-700 disabled:opacity-40 ${FOCUS_RING}`}>Expire now</button>
                    </div>
                  )}
                </div>

                <div className="mt-3 flex flex-wrap items-center gap-1.5">
                  {[1, 3, 6, 7, 12].map((m) => (
                    <button
                      key={m}
                      type="button"
                      onClick={() => setTermMonths(String(m))}
                      className={`rounded-full border px-3 py-1 text-[11px] font-semibold transition ${termMonths === String(m) ? "border-deep-violet bg-deep-violet text-white" : "border-[var(--ui-line)] text-ink/60 hover:border-deep-violet/40"}`}
                    >
                      {m} mo
                    </button>
                  ))}
                  <input
                    type="number"
                    min={1}
                    max={36}
                    value={termMonths}
                    onChange={(e) => setTermMonths(e.target.value)}
                    aria-label="Term length in months"
                    className="h-7 w-16 rounded-[2px] border border-[var(--ui-line)] bg-white px-2 text-[11px] text-ink outline-none focus:border-deep-violet"
                  />
                </div>

                <div className="mt-2 grid gap-2 sm:grid-cols-2">
                  <input
                    value={termAmount}
                    onChange={(e) => setTermAmount(e.target.value)}
                    placeholder="Amount received (USD)"
                    inputMode="decimal"
                    aria-label="Amount received in USD"
                    className="h-9 rounded-[2px] border border-[var(--ui-line)] bg-white px-2.5 text-[12px] text-ink outline-none focus:border-deep-violet"
                  />
                  <input
                    value={termRef}
                    onChange={(e) => setTermRef(e.target.value)}
                    placeholder="Bank / wire reference"
                    aria-label="Bank or wire reference"
                    className="h-9 rounded-[2px] border border-[var(--ui-line)] bg-white px-2.5 text-[12px] text-ink outline-none focus:border-deep-violet"
                  />
                </div>
                <input
                  value={termNote}
                  onChange={(e) => setTermNote(e.target.value)}
                  placeholder="Note (optional)"
                  aria-label="Term note"
                  className="mt-2 h-9 w-full rounded-[2px] border border-[var(--ui-line)] bg-white px-2.5 text-[12px] text-ink outline-none focus:border-deep-violet"
                />

                <div className="mt-2 flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={() => void applyTerm()}
                    disabled={termBusy || (!planSlugDraft && !ent?.plan_slug)}
                    className={`rounded-[2px] bg-ink px-3 py-2 text-[11.5px] font-bold text-white transition hover:bg-ink/85 disabled:opacity-40 ${FOCUS_RING}`}
                  >
                    {termBusy ? "Saving…" : "Add paid term"}
                  </button>
                  <span className="text-[10.5px] text-ink/40">
                    Extends the current end date; the amount is split across the months.
                  </span>
                </div>

                {termMsg && (
                  <p role="status" className="mt-2 rounded-[2px] border border-emerald-200 bg-emerald-50 px-3 py-2 text-[11px] font-medium text-emerald-800">
                    {termMsg}
                  </p>
                )}
                {termError && (
                  <p role="alert" className="mt-2 rounded-[2px] border border-red-200 bg-red-50 px-3 py-2 text-[11px] font-medium text-red-800">
                    {termError}
                  </p>
                )}

                {terms.length > 0 && (
                  <details className="mt-3">
                    <summary className="cursor-pointer text-[11px] font-semibold text-ink/60">
                      Term history ({terms.length})
                    </summary>
                    <ul className="mt-2 space-y-1">
                      {terms.map((term) => (
                        <li key={term.id} className="flex flex-wrap items-center justify-between gap-2 rounded-[2px] bg-ink/[0.03] px-2.5 py-1.5 text-[11px]">
                          <span className="text-ink/65">
                            {fmtDate(term.period_start)} → {fmtDate(term.period_end)} · {term.months} mo · {term.plan_name}
                          </span>
                          <span className="font-semibold text-ink">
                            {fmtCents(term.amount_cents)}
                            {term.payment_reference ? ` · ${term.payment_reference}` : ""}
                          </span>
                        </li>
                      ))}
                    </ul>
                  </details>
                )}

                <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-[var(--ui-line)] pt-3">
                  <label htmlFor="grace-days" className="text-[11px] font-semibold text-ink/60">
                    Grace after expiry (days)
                  </label>
                  <input
                    id="grace-days"
                    type="number"
                    min={0}
                    max={90}
                    value={graceDays}
                    onChange={(e) => setGraceDays(e.target.value)}
                    className="h-8 w-16 rounded-[2px] border border-[var(--ui-line)] bg-white px-2 text-[11px] text-ink outline-none focus:border-deep-violet"
                  />
                  <button type="button" onClick={() => void saveGrace()} className={`rounded-[2px] border border-[var(--ui-line)] px-2.5 py-1.5 text-[11px] font-semibold text-ink/70 ${FOCUS_RING}`}>
                    Save
                  </button>
                  {graceMsg && <span className="text-[10.5px] text-ink/50">{graceMsg}</span>}
                </div>
              </div>

              {catalog.length === 0 ? (
                <div className="grid gap-2" aria-hidden aria-label="Loading features">
                  {[1, 2, 3, 4].map((i) => <div key={i} className="h-12 animate-pulse rounded-[2px] bg-ink/[0.04]" />)}
                </div>
              ) : (
                <ul className="grid gap-2">
                  {catalog.map((f) => {
                    const hasOverride = Object.prototype.hasOwnProperty.call(draft, f.key);
                    const planValue = ent.plan_features[f.key] ?? f.default;
                    const value = hasOverride ? draft[f.key] : planValue;
                    return (
                      <li
                        key={f.key}
                        className={`rounded-[2px] border px-3.5 py-3 transition ${
                          hasOverride
                            ? "border-deep-violet/40 bg-deep-violet/[0.04]"
                            : "border-[var(--ui-line)] bg-[var(--ui-surface)]"
                        }`}
                      >
                        <div className="flex items-start gap-3">
                          <input
                            id={`feature-${f.key}`}
                            type="checkbox"
                            checked={value}
                            onChange={(e) => setFeature(f.key, planValue, e.target.checked)}
                            className={`mt-0.5 h-4 w-4 shrink-0 rounded border-[var(--ui-line-strong)] ${FOCUS_RING}`}
                          />
                          <label htmlFor={`feature-${f.key}`} className="min-w-0 flex-1 cursor-pointer">
                            <span className="flex flex-wrap items-center gap-2">
                              <span className="text-[12.5px] font-bold text-ink">{f.label}</span>
                              {hasOverride ? (
                                <span className="rounded-full bg-deep-violet px-1.5 py-0.5 text-[9.5px] font-bold uppercase tracking-wide text-white">
                                  {value ? "Forced on" : "Forced off"}
                                </span>
                              ) : (
                                <span className="rounded-full bg-ink/[0.06] px-1.5 py-0.5 text-[9.5px] font-bold uppercase tracking-wide text-ink/45">
                                  Plan default
                                </span>
                              )}
                            </span>
                            <span className="mt-0.5 block text-[11px] leading-relaxed text-ink/45">{f.description}</span>
                          </label>
                          {hasOverride && (
                            <button
                              type="button"
                              onClick={() => setFeature(f.key, planValue, planValue)}
                              className={`shrink-0 rounded-[2px] px-2 py-1 text-[10.5px] font-semibold text-ink/50 underline decoration-dotted transition hover:text-deep-violet ${FOCUS_RING}`}
                            >
                              Reset
                            </button>
                          )}
                        </div>
                      </li>
                    );
                  })}
                </ul>
              )}
            </div>

            <div className="border-t border-[var(--ui-line)] px-5 py-4">
              {saveError && (
                <div role="alert" className="mb-3 rounded-[2px] border border-red-200 bg-red-50 px-3 py-2 text-[11px] leading-relaxed text-red-700">
                  {saveError}
                </div>
              )}
              <div className="flex flex-wrap items-center justify-between gap-3">
                <p className="text-[11px] text-ink/45">
                  {Object.keys(draft).length === 0
                    ? "Inheriting the plan exactly — not on the Special list."
                    : `${Object.keys(draft).length} override${Object.keys(draft).length === 1 ? "" : "s"} · appears on the Special list`}
                </p>
                <div className="flex items-center gap-2">
                  <button
                    onClick={() => setDraft({})}
                    disabled={Object.keys(draft).length === 0 || saving}
                    className={`rounded-[2px] border border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-3 py-2 text-[11px] font-semibold text-ink/60 transition hover:border-red-300 hover:text-red-600 disabled:opacity-40 ${FOCUS_RING}`}
                  >
                    Clear all
                  </button>
                  <button
                    onClick={savePlan}
                    disabled={saving}
                    className={`rounded-[2px] bg-deep-violet px-4 py-2 text-[11px] font-bold text-white transition hover:bg-deep-violet/90 disabled:opacity-50 ${FOCUS_RING}`}
                  >
                    {saving ? "Saving…" : "Save for this tenant"}
                  </button>
                </div>
              </div>
              <p className="mt-2 text-[10.5px] text-ink/30">Click outside or press Esc to close without saving.</p>
            </div>
          </div>
        </div>
      )}

      {/* ── review modal ─────────────────────────────────── */}
      {selected && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
          <button type="button" aria-label="Close review" onClick={() => setSelected(null)} className={`absolute inset-0 bg-[var(--ui-scrim)] ${FOCUS_RING}`} />
          <div role="dialog" aria-modal="true" aria-labelledby="review-title" className="panel relative max-h-[85vh] w-full max-w-[560px] overflow-auto bg-[var(--ui-surface-solid)] p-5">
            <div className="flex items-start justify-between gap-3">
              <div>
                <p id="review-title" className="flex items-center gap-2 text-[13px] font-bold text-ink">
                  <Stars rating={selected.rating} />
                  <span className="rounded-full bg-ink/[0.06] px-2 py-0.5 text-[11px] font-bold tabular-nums">{selected.rating}★</span>
                  <span className={`rounded-full px-2 py-1 text-[10px] font-bold uppercase ring-1 ${sentimentStyle(selected.sentiment)}`}>{selected.sentiment}</span>
                </p>
                <p className="mt-1 text-[12px] font-semibold text-ink">{selected.reviewer ?? "Google user"}</p>
                <p className="text-[11px] tabular-nums text-ink/45">
                  {selected.created_at ? fmtDateTime(selected.created_at) : ""} · {selected.created_at ? fmtRelative(selected.created_at) : ""}
                </p>
              </div>
              <div className="flex items-center gap-2">
                {selected.replied ? (
                  <span className="rounded-full bg-emerald-500 px-2.5 py-1 text-[11px] font-bold uppercase text-white">Replied</span>
                ) : (
                  <span className="rounded-full bg-ink/[0.06] px-2.5 py-1 text-[11px] font-bold uppercase text-ink/50">Not replied</span>
                )}
                <button onClick={() => setSelected(null)} autoFocus className={`btn-primary !px-3 !py-1.5 ${FOCUS_RING}`}>
                  Close
                </button>
              </div>
            </div>
            <div className="mt-4 rounded-[2px] bg-ink/[0.03] p-4 ring-1 ring-[var(--ui-line)]">
              <p className="whitespace-pre-wrap text-[13px] leading-relaxed text-ink/80">{selected.text || "(No text — star rating only)"}</p>
            </div>
            <div className="mt-4 flex flex-wrap items-center gap-2">
              <button
                onClick={async () => { try { await navigator.clipboard.writeText(selected.text || ""); } catch { /* clipboard unavailable */ } }}
                className={`btn-secondary !px-3 !py-2 ${FOCUS_RING}`}
              >
                Copy text
              </button>
              <span className="rounded-full bg-[var(--ui-surface)] px-3 py-2 text-[11px] tabular-nums text-ink/40 ring-1 ring-[var(--ui-line)]">ID {selected.id.slice(0, 8)}…</span>
            </div>
            <p className="mt-3 text-center text-[11px] text-ink/30">Click outside to close · Esc</p>
          </div>
        </div>
      )}

      <p className="pb-2 text-center text-[11px] text-ink/25">Tenant ID {tenant.id} · Read-only view · Data live from PostgreSQL</p>
    </div>
  );
}
