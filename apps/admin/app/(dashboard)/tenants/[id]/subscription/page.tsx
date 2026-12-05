"use client";

import Link from "next/link";
import { use, useCallback, useEffect, useRef, useState } from "react";

import {
  assignSubscriptionTerm,
  fetchPlans,
  fetchSubscriptionConfig,
  fetchSubscriptionDetail,
  saveSubscriptionConfig,
  setSubscriptionStatus,
  updateSubscriptionAllowance,
  type AdminPlan,
  type SubscriptionConfig,
  type SubscriptionDetail,
  type SubscriptionTerm,
} from "@/lib/billing-api";

const FOCUS_RING = "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-deep-violet";

function fmtCents(c: number): string {
  const sign = c < 0 ? "-" : "";
  return `${sign}$${(Math.abs(c) / 100).toFixed(2)}`;
}

function fmtDate(iso: string | null): string {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleDateString(undefined, {
      month: "short",
      day: "numeric",
      year: "numeric",
    });
  } catch {
    return iso;
  }
}

function statusPill(status: string | null | undefined): string {
  switch (status) {
    case "active":
      return "bg-emerald-50 text-emerald-700 ring-1 ring-emerald-200";
    case "trialing":
      return "bg-sky-50 text-sky-700 ring-1 ring-sky-200";
    case "canceled":
      return "bg-amber-50 text-amber-700 ring-1 ring-amber-200";
    case "expired":
      return "bg-red-50 text-red-700 ring-1 ring-red-200";
    default:
      return "bg-ink/[0.06] text-ink/60";
  }
}

export default function TenantSubscriptionPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const [detail, setDetail] = useState<SubscriptionDetail | null>(null);
  const [plans, setPlans] = useState<AdminPlan[]>([]);
  const [cfg, setCfg] = useState<SubscriptionConfig | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Assignment form.
  const [planSlug, setPlanSlug] = useState("");
  const [months, setMonths] = useState("12");
  const [amount, setAmount] = useState("");
  const [reference, setReference] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const idemRef = useRef("");

  // Lifecycle.
  const [lifecycleBusy, setLifecycleBusy] = useState(false);

  // Grace config.
  const [graceDays, setGraceDays] = useState("3");
  const [graceMsg, setGraceMsg] = useState<string | null>(null);

  // Allowance editing (changes next month's credit).
  const [allowanceDraft, setAllowanceDraft] = useState("");
  const [allowanceBusy, setAllowanceBusy] = useState(false);
  const [allowanceMsg, setAllowanceMsg] = useState<string | null>(null);
  const [allowanceError, setAllowanceError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [d, p, c] = await Promise.all([
        fetchSubscriptionDetail(id),
        fetchPlans(),
        fetchSubscriptionConfig(),
      ]);
      setDetail(d);
      setPlans((p ?? []).filter((x) => x.is_active));
      setCfg(c);
      setPlanSlug(d.plan_slug ?? "");
      setGraceDays(String(c.subscription_grace_days));
      setAllowanceDraft(String(d.active_term?.credit_allowance_cents ?? d.subscription?.credit_allowance_cents ?? 0));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load subscription.");
    } finally {
      setLoading(false);
    }
  }, [id]);

  useEffect(() => { void load(); }, [load]);

  const assign = useCallback(async () => {
    const m = Number(months);
    if (!planSlug) { setFormError("Choose a plan."); return; }
    if (!Number.isFinite(m) || m < 1 || m > 36) { setFormError("Months must be 1–36."); return; }
    const cents = Math.max(0, Math.round(Number(amount || "0") * 100));
    if (!Number.isFinite(cents)) { setFormError("Amount must be a number."); return; }
    if (!idemRef.current) {
      idemRef.current = typeof crypto !== "undefined" && crypto.randomUUID
        ? crypto.randomUUID()
        : `term-${id}-${Date.now()}-${Math.random().toString(36).slice(2)}`;
    }
    setBusy(true);
    setMessage(null);
    setFormError(null);
    try {
      const allowanceCents = Math.max(0, Math.round(Number(allowanceDraft || "0") * 100));
      if (!Number.isFinite(allowanceCents)) { setFormError("Monthly credit must be a number."); return; }
      await assignSubscriptionTerm(id, {
        plan_slug: planSlug,
        months: m,
        amount_cents: cents,
        credit_allowance_cents: allowanceCents,
        payment_reference: reference.trim() || null,
        note: note.trim() || null,
        idempotency_key: idemRef.current,
      });
      idemRef.current = "";
      setAmount(""); setReference(""); setNote("");
      setMessage("Term saved. The tenant’s access now runs through the new end date.");
      await load();
    } catch (e) {
      setFormError(e instanceof Error ? e.message : "Could not save the term.");
    } finally {
      setBusy(false);
    }
  }, [id, months, amount, reference, note, planSlug, load]);

  const changeStatus = useCallback(async (status: "active" | "canceled" | "expired") => {
    if (!window.confirm(`Set this subscription to "${status}"?`)) return;
    setLifecycleBusy(true);
    setMessage(null);
    setFormError(null);
    try {
      await setSubscriptionStatus(id, status);
      setMessage(status === "canceled" ? "Canceled — access continues until the period end." : `Subscription ${status}.`);
      await load();
    } catch (e) {
      setFormError(e instanceof Error ? e.message : "Could not change status.");
    } finally {
      setLifecycleBusy(false);
    }
  }, [id, load]);

  const saveAllowance = useCallback(async () => {
    const cents = Math.max(0, Math.round(Number(allowanceDraft || "0") * 100));
    if (!Number.isFinite(cents)) { setAllowanceError("Enter a number."); return; }
    setAllowanceBusy(true);
    setAllowanceError(null);
    setAllowanceMsg(null);
    try {
      await updateSubscriptionAllowance(id, cents);
      setAllowanceMsg("Saved — the new allowance applies from the next month.");
      await load();
    } catch (e) {
      setAllowanceError(e instanceof Error ? e.message : "Could not save the allowance.");
    } finally {
      setAllowanceBusy(false);
    }
  }, [id, allowanceDraft, load]);

  const saveGrace = useCallback(async () => {
    const days = Number(graceDays);
    if (!Number.isFinite(days) || days < 0 || days > 90) { setGraceMsg("Must be 0–90."); return; }
    try {
      const next = await saveSubscriptionConfig(days);
      setGraceDays(String(next.subscription_grace_days));
      setGraceMsg("Saved.");
    } catch (e) {
      setGraceMsg(e instanceof Error ? e.message : "Save failed.");
    }
  }, [graceDays]);

  if (loading) {
    return (
      <div className="space-y-4" aria-label="Loading subscription">
        <div className="h-7 w-64 animate-pulse rounded-full bg-[var(--ui-sunken)]" />
        <div className="grid gap-3 lg:grid-cols-3">
          {[1, 2, 3].map((i) => <div key={i} className="panel h-28 animate-pulse" />)}
        </div>
        <div className="panel h-72 animate-pulse" />
      </div>
    );
  }

  if (error || !detail) {
    return (
      <div className="panel p-10 text-center">
        <p className="text-[14px] font-bold text-ink">{error ?? "Not found."}</p>
        <Link href={`/tenants/${encodeURIComponent(id)}`} className="mt-3 inline-block text-[12px] font-semibold text-deep-violet hover:underline">
          ← Back to tenant
        </Link>
      </div>
    );
  }

  const sub = detail.subscription;
  const active = detail.active_term;
  const allowance = active?.credit_allowance_cents ?? sub?.credit_allowance_cents ?? 0;
  const monthlyIncluded = detail.plan_included_credit_cents;
  const monthlyCharge = sub?.interval_months && sub.paid_amount_cents > 0
    ? Math.floor(sub.paid_amount_cents / (sub.interval_months || 1))
    : null;
  const monthlyTotal = monthlyIncluded + (monthlyCharge ?? 0);

  return (
    <div className="space-y-5">
      <div className="admin-rise flex flex-wrap items-end justify-between gap-3">
        <div>
          <Link href={`/tenants/${encodeURIComponent(id)}`} className="text-[11px] font-semibold text-deep-violet hover:underline">
            ← Back to tenant
          </Link>
          <h1 className="mt-1 text-[24px] font-bold leading-none tracking-tight text-ink">Subscription</h1>
          <p className="mt-2 max-w-[640px] text-[13px] font-medium leading-relaxed text-ink/60">
            {detail.email} · {detail.plan_name ?? detail.plan_slug ?? "No plan"} — wire-transfer terms,
            what each month includes, and the full history.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <span className={`rounded-full px-3 py-1.5 text-[11px] font-bold uppercase tracking-wide ${statusPill(sub?.status)}`}>
            {sub?.status ?? "none"}
          </span>
          {sub?.interval_months ? (
            <span className="rounded-full bg-ink/[0.06] px-3 py-1.5 text-[11px] font-bold text-ink/60">
              {sub.interval_months} months
            </span>
          ) : null}
        </div>
      </div>

      {/* Current state */}
      <section className="admin-rise grid gap-3 lg:grid-cols-3">
        <div className="panel p-4">
          <p className="text-[10px] font-bold uppercase tracking-[0.14em] text-ink/40">Current term</p>
          <p className="mt-2 text-[15px] font-bold text-ink">
            {active ? `${active.months} months · ${active.plan_name}` : "No paid term yet"}
          </p>
          <p className="mt-1 text-[11.5px] text-ink/50">
            {active
              ? `${fmtDate(active.period_start)} → ${fmtDate(active.period_end)}`
              : "Assign a term below after the transfer arrives."}
          </p>
        </div>
        <div className="panel p-4">
          <p className="text-[10px] font-bold uppercase tracking-[0.14em] text-ink/40">Prepaid amount</p>
          <p className="mt-2 text-[15px] font-bold text-ink">{fmtCents(active?.amount_cents ?? 0)}</p>
          <p className="mt-1 text-[11.5px] text-ink/50">
            {monthlyCharge !== null ? `≈ ${fmtCents(monthlyCharge)} per month · ${active?.payment_method ?? "wire"}` : "Recorded at the wire transfer"}
          </p>
        </div>
        <div className="panel p-4">
          <p className="text-[10px] font-bold uppercase tracking-[0.14em] text-ink/40">Monthly AI credit</p>
          <p className="mt-2 text-[15px] font-bold text-ink">{fmtCents(allowance)}</p>
          <p className="mt-1 text-[11.5px] text-ink/50">
            The wallet resets to this at each month boundary. Leftover is archived, never carried.
          </p>
        </div>
        <div className="panel p-4">
          <p className="text-[10px] font-bold uppercase tracking-[0.14em] text-ink/40">Monthly access</p>
          <p className="mt-2 text-[15px] font-bold text-ink">{detail.plan_name ?? "—"}</p>
          <p className="mt-1 text-[11.5px] text-ink/50">
            Full plan every month of the term — never reduced pro-rata.
          </p>
        </div>
      </section>

      {/* What each month includes */}
      <section className="admin-rise panel p-5">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h2 className="text-[14px] font-bold text-ink">What each month includes</h2>
          <span className="text-[11px] text-ink/45">Plan: {detail.plan_name}</span>
        </div>
        <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <div className="rounded-[2px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3.5">
            <p className="text-[10px] font-bold uppercase tracking-[0.12em] text-ink/40">Included AI credit</p>
            <p className="mt-1 text-[18px] font-bold text-ink">{fmtCents(monthlyIncluded)}</p>
            <p className="mt-0.5 text-[10.5px] text-ink/45">Fresh every month of the term</p>
          </div>
          <div className="rounded-[2px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3.5">
            <p className="text-[10px] font-bold uppercase tracking-[0.12em] text-ink/40">Prepaid monthly share</p>
            <p className="mt-1 text-[18px] font-bold text-ink">{monthlyCharge !== null ? fmtCents(monthlyCharge) : "—"}</p>
            <p className="mt-0.5 text-[10.5px] text-ink/45">Total prepaid ÷ months</p>
          </div>
          <div className="rounded-[2px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3.5">
            <p className="text-[10px] font-bold uppercase tracking-[0.12em] text-ink/40">Monthly credit</p>
            <p className="mt-1 text-[18px] font-bold text-deep-violet">{fmtCents(allowance)}</p>
            <p className="mt-0.5 text-[10.5px] text-ink/45">Reset to this at month start</p>
          </div>
          <div className="rounded-[2px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3.5">
            <p className="text-[10px] font-bold uppercase tracking-[0.12em] text-ink/40">Features</p>
            <p className="mt-1 text-[13px] font-bold text-ink">
              {Object.entries(detail.features).filter(([, v]) => v).length} of {Object.keys(detail.features).length} enabled
            </p>
            <p className="mt-0.5 text-[10.5px] text-ink/45">Full plan access</p>
          </div>
        </div>

        <details className="mt-4">
          <summary className="cursor-pointer text-[12px] font-semibold text-ink/60">
            Feature details
          </summary>
          <ul className="mt-2 grid gap-1.5 sm:grid-cols-2">
            {Object.entries(detail.features).map(([key, value]) => (
              <li key={key} className="flex items-center justify-between gap-2 rounded-[2px] bg-ink/[0.03] px-2.5 py-1.5 text-[11px]">
                <span className="text-ink/70">{key}</span>
                <span className={`font-bold ${value ? "text-emerald-700" : "text-ink/35"}`}>
                  {value ? "Included" : "Not included"}
                </span>
              </li>
            ))}
          </ul>
        </details>
      </section>

      {/* Monthly AI credit allowance */}
      <section className="admin-rise panel p-5">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0">
            <h2 className="text-[14px] font-bold text-ink">Monthly AI credit allowance</h2>
            <p className="mt-1 max-w-2xl text-[12px] leading-relaxed text-ink/50">
              How much credit the tenant gets at the start of each month of the term. This is
              <strong className="text-ink/70"> separate from the money paid</strong> — money is bookkeeping;
              credit is what they can spend. At each month boundary the wallet is reset to this amount,
              and anything left over is archived below (never carried to the next month).
            </p>
          </div>
          <div className="flex items-center gap-2">
            <input
              value={allowanceDraft}
              onChange={(e) => setAllowanceDraft(e.target.value)}
              inputMode="decimal"
              aria-label="Monthly AI credit allowance in USD"
              className="h-10 w-32 rounded-[2px] border border-[var(--ui-line-strong)] bg-white px-2.5 text-[12px] text-ink outline-none focus:border-deep-violet"
            />
            <button
              type="button"
              onClick={() => void saveAllowance()}
              disabled={allowanceBusy}
              className={`h-10 rounded-[2px] bg-deep-violet px-4 text-[12px] font-bold text-white transition hover:bg-deep-violet/90 disabled:opacity-40 ${FOCUS_RING}`}
            >
              {allowanceBusy ? "Saving…" : "Save allowance"}
            </button>
          </div>
        </div>
        {allowanceError && (
          <p role="alert" className="mt-3 rounded-[2px] border border-red-200 bg-red-50 px-3 py-2 text-[11.5px] font-medium text-red-700">
            {allowanceError}
          </p>
        )}
        {allowanceMsg && (
          <p role="status" className="mt-3 rounded-[2px] border border-emerald-200 bg-emerald-50 px-3 py-2 text-[11.5px] font-medium text-emerald-800">
            {allowanceMsg}
          </p>
        )}

        <div className="mt-4 grid gap-2 border-t border-[var(--ui-line)] pt-4 sm:grid-cols-2">
          <div className="rounded-[2px] bg-ink/[0.03] px-3.5 py-3">
            <p className="text-[11px] font-bold text-ink">Money paid vs credit</p>
            <p className="mt-1 text-[11px] leading-relaxed text-ink/55">
              “Money received” is what you recorded from the wire transfer — it does not set the credit.
              “Monthly AI credit” is the allowance the tenant spends. You can change either independently.
            </p>
          </div>
          <div className="rounded-[2px] bg-ink/[0.03] px-3.5 py-3">
            <p className="text-[11px] font-bold text-ink">What happens at month end</p>
            <p className="mt-1 text-[11px] leading-relaxed text-ink/55">
              Unused credit expires. The tenant sees the allowance again, and the leftover is archived
              below so you can see who used their allowance and who did not.
            </p>
          </div>
        </div>
      </section>

      {/* Credit snapshots / audit log */}
      <section className="admin-rise panel overflow-hidden">
        <div className="border-b border-[var(--ui-line)] px-5 py-4">
          <h2 className="text-[14px] font-bold text-ink">Month-by-month credit log</h2>
          <p className="mt-0.5 text-[11.5px] text-ink/45">
            Allowance, spend and leftover are archived each month. This is the audit trail.
          </p>
        </div>
        {detail.snapshots.length === 0 ? (
          <p className="px-5 py-8 text-center text-[12px] text-ink/45">
            No month records yet — they appear as each month of the term completes.
          </p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-[12px]">
              <thead>
                <tr className="border-b border-[var(--ui-line)] bg-ink/[0.02] text-left text-[10px] font-bold uppercase tracking-[0.12em] text-ink/45">
                  <th className="px-5 py-2.5">Month</th>
                  <th className="px-4 py-2.5 text-right">Allowance</th>
                  <th className="px-4 py-2.5 text-right">Spent</th>
                  <th className="px-4 py-2.5 text-right">Leftover (archived)</th>
                  <th className="px-5 py-2.5 text-right">Balance after reset</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--ui-line)]">
                {detail.snapshots.map((s) => (
                  <tr key={s.id} className="hover:bg-ink/[0.02]">
                    <td className="px-5 py-3 text-ink/70">{fmtDate(s.month_start)} → {fmtDate(s.month_end)}</td>
                    <td className="px-4 py-3 text-right tabular-nums font-semibold text-ink">{fmtCents(s.allowance_cents)}</td>
                    <td className="px-4 py-3 text-right tabular-nums text-ink/70">{fmtCents(s.spent_cents)}</td>
                    <td className="px-4 py-3 text-right tabular-nums text-red-600">{fmtCents(s.leftover_cents)}</td>
                    <td className="px-5 py-3 text-right tabular-nums text-ink/70">{fmtCents(s.balance_after_cents)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Assign a term */}
      <section className="admin-rise panel p-5">
        <h2 className="text-[14px] font-bold text-ink">Assign a paid term</h2>
        <p className="mt-1 text-[12px] text-ink/50">
          Money arrived by wire transfer? Record the plan, length, amount received and the monthly AI credit
          allowance. Money is bookkeeping; the allowance is what the tenant spends each month. The tenant gets
          the full plan for every month of the term.
        </p>

        <div className="mt-4 grid gap-3">
          <div className="grid gap-3 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_minmax(0,1fr)_auto]">
            <div>
              <label className="mb-1 block text-[11px] font-semibold text-ink/55">Plan</label>
              <select
                value={planSlug}
                onChange={(e) => setPlanSlug(e.target.value)}
                aria-label="Plan"
                className="h-10 w-full rounded-[2px] border border-[var(--ui-line-strong)] bg-white px-2.5 text-[12px] text-ink outline-none focus:border-deep-violet"
              >
                {plans.map((p) => (
                  <option key={p.slug} value={p.slug}>{p.name}</option>
                ))}
              </select>
            </div>
            <div>
              <label className="mb-1 block text-[11px] font-semibold text-ink/55">Months</label>
              <div className="flex gap-1.5">
                {[1, 3, 6, 7, 12].map((m) => (
                  <button
                    key={m}
                    type="button"
                    onClick={() => setMonths(String(m))}
                    className={`h-10 rounded-full border px-3 text-[11.5px] font-semibold transition ${months === String(m) ? "border-deep-violet bg-deep-violet text-white" : "border-[var(--ui-line)] text-ink/60 hover:border-deep-violet/40"}`}
                  >
                    {m} mo
                  </button>
                ))}
                <input
                  type="number"
                  min={1}
                  max={36}
                  value={months}
                  onChange={(e) => setMonths(e.target.value)}
                  aria-label="Months"
                  className="h-10 w-16 rounded-[2px] border border-[var(--ui-line-strong)] bg-white px-2 text-[12px] text-ink outline-none focus:border-deep-violet"
                />
              </div>
            </div>
            <div>
              <label className="mb-1 block text-[11px] font-semibold text-ink/55">Amount received (USD)</label>
              <input
                value={amount}
                onChange={(e) => setAmount(e.target.value)}
                inputMode="decimal"
                placeholder="0.00"
                aria-label="Amount received in USD"
                className="h-10 w-full rounded-[2px] border border-[var(--ui-line-strong)] bg-white px-2.5 text-[12px] text-ink outline-none focus:border-deep-violet"
              />
            </div>
            <div>
              <label className="mb-1 block text-[11px] font-semibold text-ink/55">Monthly AI credit (USD)</label>
              <input
                value={allowanceDraft}
                onChange={(e) => setAllowanceDraft(e.target.value)}
                inputMode="decimal"
                placeholder="20.00"
                aria-label="Monthly AI credit allowance in USD"
                className="h-10 w-full rounded-[2px] border border-[var(--ui-line-strong)] bg-white px-2.5 text-[12px] text-ink outline-none focus:border-deep-violet"
              />
              <p className="mt-1 text-[10.5px] text-ink/45">Reset to this at the start of each month</p>
            </div>
            <div className="flex items-end">
              <button
                type="button"
                onClick={() => void assign()}
                disabled={busy}
                className={`h-10 rounded-[2px] bg-ink px-4 text-[12px] font-bold text-white transition hover:bg-ink/85 disabled:opacity-40 ${FOCUS_RING}`}
              >
                {busy ? "Saving…" : "Assign term"}
              </button>
            </div>
          </div>

          <div className="grid gap-3 lg:grid-cols-2">
            <input
              value={reference}
              onChange={(e) => setReference(e.target.value)}
              placeholder="Bank / wire reference"
              aria-label="Bank or wire reference"
              className="h-10 rounded-[2px] border border-[var(--ui-line-strong)] bg-white px-2.5 text-[12px] text-ink outline-none focus:border-deep-violet"
            />
            <input
              value={note}
              onChange={(e) => setNote(e.target.value)}
              placeholder="Note (optional)"
              aria-label="Note"
              className="h-10 rounded-[2px] border border-[var(--ui-line-strong)] bg-white px-2.5 text-[12px] text-ink outline-none focus:border-deep-violet"
            />
          </div>

          {formError && (
            <p role="alert" className="rounded-[2px] border border-red-200 bg-red-50 px-3 py-2 text-[11.5px] font-medium text-red-700">
              {formError}
            </p>
          )}
          {message && (
            <p role="status" className="rounded-[2px] border border-emerald-200 bg-emerald-50 px-3 py-2 text-[11.5px] font-medium text-emerald-800">
              {message}
            </p>
          )}
        </div>
      </section>

      {/* Lifecycle + grace */}
      <section className="admin-rise panel p-5">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0">
            <h2 className="text-[14px] font-bold text-ink">Lifecycle</h2>
            <p className="mt-1 text-[12px] text-ink/50">
              Cancel keeps access until the period end; expire cuts now; reactivate restores.
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <button type="button" onClick={() => void changeStatus("active")} disabled={lifecycleBusy} className={`rounded-[2px] border border-[var(--ui-line-strong)] px-3 py-2 text-[11.5px] font-semibold text-ink/70 disabled:opacity-40 ${FOCUS_RING}`}>
              Reactivate
            </button>
            <button type="button" onClick={() => void changeStatus("canceled")} disabled={lifecycleBusy} className={`rounded-[2px] border border-[var(--ui-line-strong)] px-3 py-2 text-[11.5px] font-semibold text-ink/70 disabled:opacity-40 ${FOCUS_RING}`}>
              Cancel at end
            </button>
            <button type="button" onClick={() => void changeStatus("expired")} disabled={lifecycleBusy} className={`rounded-[2px] border border-red-200 px-3 py-2 text-[11.5px] font-semibold text-red-700 disabled:opacity-40 ${FOCUS_RING}`}>
              Expire now
            </button>
          </div>
        </div>
        <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-[var(--ui-line)] pt-4">
          <label htmlFor="grace" className="text-[11px] font-semibold text-ink/55">Grace after expiry (days)</label>
          <input
            id="grace"
            type="number"
            min={0}
            max={90}
            value={graceDays}
            onChange={(e) => setGraceDays(e.target.value)}
            className="h-9 w-16 rounded-[2px] border border-[var(--ui-line-strong)] bg-white px-2 text-[12px] text-ink outline-none focus:border-deep-violet"
          />
          <button type="button" onClick={() => void saveGrace()} className={`rounded-[2px] border border-[var(--ui-line-strong)] px-3 py-2 text-[11.5px] font-semibold text-ink/70 ${FOCUS_RING}`}>
            Save
          </button>
          {graceMsg && <span className="text-[11px] text-ink/50">{graceMsg}</span>}
        </div>
      </section>

      {/* History */}
      <section className="admin-rise panel overflow-hidden">
        <div className="border-b border-[var(--ui-line)] px-5 py-4">
          <h2 className="text-[14px] font-bold text-ink">Term history</h2>
          <p className="mt-0.5 text-[11.5px] text-ink/45">Every payment recorded, newest first.</p>
        </div>
        {detail.terms.length === 0 ? (
          <p className="px-5 py-8 text-center text-[12px] text-ink/45">No terms recorded yet.</p>
        ) : (
          <table className="w-full text-[12px]">
            <thead>
              <tr className="border-b border-[var(--ui-line)] bg-ink/[0.02] text-left text-[10px] font-bold uppercase tracking-[0.12em] text-ink/45">
                <th className="px-5 py-2.5">Plan</th>
                <th className="px-4 py-2.5">Months</th>
                <th className="px-4 py-2.5 text-right">Amount</th>
                <th className="px-4 py-2.5 text-right">Per month</th>
                <th className="px-4 py-2.5">Period</th>
                <th className="px-4 py-2.5">Method</th>
                <th className="px-4 py-2.5">Reference</th>
                <th className="px-5 py-2.5">By</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--ui-line)]">
              {detail.terms.map((t) => (
                <tr key={t.id} className="hover:bg-ink/[0.02]">
                  <td className="px-5 py-3 font-semibold text-ink">{t.plan_name}</td>
                  <td className="px-4 py-3 tabular-nums text-ink/70">{t.months}</td>
                  <td className="px-4 py-3 text-right tabular-nums font-bold text-ink">{fmtCents(t.amount_cents)}</td>
                  <td className="px-4 py-3 text-right tabular-nums text-ink/55">{fmtCents(t.monthly_amount_cents)}</td>
                  <td className="px-4 py-3 text-ink/60">{fmtDate(t.period_start)} → {fmtDate(t.period_end)}</td>
                  <td className="px-4 py-3 uppercase text-ink/55">{t.payment_method ?? "—"}</td>
                  <td className="px-4 py-3 text-ink/55">{t.payment_reference ?? "—"}</td>
                  <td className="px-5 py-3 text-ink/55">{t.created_by ?? "admin"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </div>
  );
}
