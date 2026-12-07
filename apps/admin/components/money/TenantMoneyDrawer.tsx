"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import {
  fetchSubscriptionDetail,
  fetchTenantBilling,
  type SubscriptionDetail,
  type TenantBilling,
} from "@/lib/billing-api";

/**
 * One tenant's money in one place: wallet, plan/term, allowance, recent ledger
 * entries and the last months of credit. Read-only composition of the same
 * endpoints the full pages use, so it can never disagree with them.
 */
const FOCUS_RING =
  "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-deep-violet";

function fmtCents(cents: number): string {
  const sign = cents < 0 ? "-" : "";
  return `${sign}$${(Math.abs(cents) / 100).toFixed(2)}`;
}

function fmtDate(iso: string | null | undefined): string {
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

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="border-b border-[var(--ui-line)] px-5 py-4 last:border-b-0">
      <h3 className="text-[10px] font-bold uppercase tracking-[0.14em] text-ink/40">{title}</h3>
      <div className="mt-2">{children}</div>
    </section>
  );
}

function Line({ label, value, tone }: { label: string; value: string; tone?: string }) {
  return (
    <div className="flex items-baseline justify-between gap-3 text-[12px]">
      <span className="text-ink/50">{label}</span>
      <span className={`tabular-nums font-semibold ${tone ?? "text-ink"}`}>{value}</span>
    </div>
  );
}

export default function TenantMoneyDrawer({
  tenantId,
  email,
  onClose,
}: {
  tenantId: string;
  email?: string | null;
  onClose: () => void;
}) {
  const [billing, setBilling] = useState<TenantBilling | null>(null);
  const [detail, setDetail] = useState<SubscriptionDetail | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setBilling(null);
    setDetail(null);
    setError(null);
    Promise.all([fetchTenantBilling(tenantId), fetchSubscriptionDetail(tenantId)])
      .then(([b, d]) => {
        if (cancelled) return;
        setBilling(b);
        setDetail(d);
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof Error ? e.message : "Could not load this tenant's money.");
      });
    return () => {
      cancelled = true;
    };
  }, [tenantId]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const sub = detail?.subscription;
  const term = detail?.active_term;
  const allowance = term?.credit_allowance_cents ?? sub?.credit_allowance_cents ?? 0;
  const displayEmail = billing?.email ?? detail?.email ?? email ?? tenantId;

  return (
    <div className="fixed inset-0 z-50 flex justify-end">
      <button
        type="button"
        aria-label="Close money details"
        onClick={onClose}
        className="absolute inset-0 bg-[var(--ui-scrim)]"
      />
      <aside
        role="dialog"
        aria-modal="true"
        aria-label={`Money for ${displayEmail}`}
        className="relative flex h-full w-full max-w-[440px] flex-col overflow-y-auto bg-[var(--ui-surface-solid)] shadow-2xl"
      >
        <header className="sticky top-0 z-10 flex items-start justify-between gap-3 border-b border-[var(--ui-line)] bg-[var(--ui-surface-solid)] px-5 py-4">
          <div className="min-w-0">
            <p className="text-[10px] font-bold uppercase tracking-[0.14em] text-ink/40">Tenant money</p>
            <h2 className="mt-0.5 truncate text-[15px] font-bold text-ink" title={displayEmail}>
              {displayEmail}
            </h2>
            <p className="mt-0.5 truncate font-mono text-[10px] text-ink/35">{tenantId}</p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className={`shrink-0 rounded-[2px] border border-[var(--ui-line-strong)] px-2.5 py-1 text-[12px] font-bold text-ink/60 hover:text-ink ${FOCUS_RING}`}
          >
            ✕
          </button>
        </header>

        {error ? (
          <p role="alert" className="m-5 rounded-[2px] border border-red-200 bg-red-50 px-3 py-2 text-[12px] font-medium text-red-700">
            {error}
          </p>
        ) : !billing || !detail ? (
          <div className="space-y-3 p-5" aria-hidden>
            {[1, 2, 3].map((i) => (
              <div key={i} className="h-16 animate-pulse rounded-[2px] bg-[var(--ui-sunken)]" />
            ))}
          </div>
        ) : (
          <div className="pb-6">
            <Section title="Wallet (spendable AI credit)">
              <div className="space-y-1.5">
                <Line
                  label="Available"
                  value={fmtCents(billing.balance_cents)}
                  tone={billing.balance_cents < 0 ? "text-red-600" : "text-ink"}
                />
                <Line label="Held by in-flight calls" value={fmtCents(billing.held_cents)} />
                <Line label="Total" value={fmtCents(billing.total_cents)} />
                <Line
                  label="Status"
                  value={billing.status}
                  tone={
                    billing.status === "ok"
                      ? "text-emerald-700"
                      : billing.status === "debt"
                        ? "text-red-600"
                        : "text-amber-700"
                  }
                />
              </div>
            </Section>

            <Section title="Plan & term">
              <div className="space-y-1.5">
                <Line label="Plan" value={detail.plan_name ?? detail.plan_slug ?? "No plan"} />
                <Line label="Subscription" value={sub?.status ?? "none"} />
                <Line
                  label="Current term"
                  value={term ? `${term.months} months · ${term.plan_name}` : "No paid term"}
                />
                <Line
                  label="Runs"
                  value={term ? `${fmtDate(term.period_start)} → ${fmtDate(term.period_end)}` : "—"}
                />
                <Line label="Paid for the term" value={fmtCents(term?.amount_cents ?? 0)} />
                <Line label="AI credit each month" value={fmtCents(allowance)} />
                <Line
                  label="= Sayvors tokens"
                  value={Math.round((allowance / 100) * 1000).toLocaleString()}
                />
              </div>
            </Section>

            <Section title="Last months of credit">
              {detail.snapshots.length === 0 ? (
                <p className="text-[12px] text-ink/40">No months recorded yet.</p>
              ) : (
                <ul className="space-y-1.5">
                  {detail.snapshots.slice(0, 5).map((s) => (
                    <li key={s.id} className="flex items-baseline justify-between gap-3 text-[11.5px]">
                      <span className="truncate text-ink/55">
                        {fmtDate(s.month_start)} → {fmtDate(s.month_end)}
                      </span>
                      <span className="shrink-0 tabular-nums text-ink/70">
                        {fmtCents(s.allowance_cents)} · spent {fmtCents(s.spent_cents)} ·{" "}
                        <span className="text-red-600">left {fmtCents(s.leftover_cents)}</span>
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </Section>

            <Section title="Recent wallet activity">
              {billing.ledger.length === 0 ? (
                <p className="text-[12px] text-ink/40">No ledger entries.</p>
              ) : (
                <ul className="space-y-1.5">
                  {billing.ledger.slice(0, 6).map((entry) => (
                    <li key={entry.id} className="flex items-baseline justify-between gap-3 text-[11.5px]">
                      <span className="min-w-0 truncate text-ink/55" title={entry.note ?? entry.kind}>
                        {fmtDate(entry.created_at)} · {entry.kind}
                        {entry.model_id ? ` · ${entry.model_id}` : ""}
                      </span>
                      <span
                        className={`shrink-0 tabular-nums font-semibold ${
                          entry.amount_cents < 0 ? "text-red-600" : "text-emerald-700"
                        }`}
                      >
                        {fmtCents(entry.amount_cents)}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </Section>

            <div className="flex flex-wrap gap-2 px-5 pt-4">
              <Link
                href={`/tenants/${encodeURIComponent(tenantId)}#billing`}
                className={`rounded-[2px] bg-deep-violet px-3 py-2 text-[11.5px] font-bold text-white hover:bg-deep-violet/90 ${FOCUS_RING}`}
              >
                Open tenant
              </Link>
              <Link
                href={`/tenants/${encodeURIComponent(tenantId)}/subscription`}
                className={`rounded-[2px] border border-[var(--ui-line-strong)] px-3 py-2 text-[11.5px] font-semibold text-ink/70 hover:text-deep-violet ${FOCUS_RING}`}
              >
                Subscription & terms
              </Link>
            </div>
          </div>
        )}
      </aside>
    </div>
  );
}
