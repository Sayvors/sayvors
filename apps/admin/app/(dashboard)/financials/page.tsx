"use client";

import { useCallback, useEffect, useState } from "react";
import { fetchFinancials, patchFinance, type FinanceResponse, type FinanceRow } from "@/lib/admin-api";
import WhatsAppSpendPanel from "@/components/financials/WhatsAppSpendPanel";
import TenantMoneyDrawer from "@/components/money/TenantMoneyDrawer";

/* Admin financials: per-tenant monthly finance rows + rollups. Admin marks
 * paid, sets collected amounts and adds extra-cost adjustments/notes. */

const FOCUS_RING = "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-deep-violet";
const PAGE_SIZE = 50;

const STATUS_CHIP: Record<string, string> = {
  unpaid: "bg-red-100 text-red-700",
  paid: "bg-emerald-100 text-emerald-700",
  partial: "bg-amber-100 text-amber-700",
};

function fmtDollars(cents: number): string {
  return `$${((cents ?? 0) / 100).toLocaleString(undefined, { maximumFractionDigits: 2 })}`;
}

function fmtMicro(micro: number): string {
  return `$${((micro ?? 0) / 1_000_000).toLocaleString(undefined, { maximumFractionDigits: 2 })}`;
}

function currentMonth(): string {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
}

export default function FinancialsPage() {
  const [month, setMonth] = useState(currentMonth());
  const [items, setItems] = useState<FinanceRow[]>([]);
  const [totals, setTotals] = useState<FinanceResponse["totals"] | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState<FinanceRow | null>(null);
  const [edStatus, setEdStatus] = useState("unpaid");
  const [edCollected, setEdCollected] = useState("");
  const [edExtra, setEdExtra] = useState("");
  const [edNote, setEdNote] = useState("");
  const [saving, setSaving] = useState(false);
  const [drawerTenant, setDrawerTenant] = useState<{ id: string; email: string | null } | null>(null);

  const load = useCallback(() => {
    setLoading(true);
    setError(null);
    fetchFinancials(month, PAGE_SIZE, 0)
      .then((data) => { setItems(data.items ?? []); setTotals(data.totals ?? null); })
      .catch((e) => setError(e instanceof Error ? e.message : "Could not load financials."))
      .finally(() => setLoading(false));
  }, [month]);

  useEffect(() => { load(); }, [load]);

  const openEdit = (row: FinanceRow) => {
    setEditing(row);
    setEdStatus(row.status);
    setEdCollected((row.collected_cents / 100).toFixed(2));
    setEdExtra((((row.adjustments?.extra_cost_cents as number) ?? 0) / 100).toFixed(2));
    setEdNote(row.note ?? "");
  };

  /** One-click confirm of the auto-computed received amount. */
  const acceptReceived = async (row: FinanceRow) => {
    const suggested =
      row.billed_cents > 0 && row.payments_cents >= row.billed_cents ? "paid" : "partial";
    setError(null);
    try {
      await patchFinance(row.tenant_id, month, {
        status: suggested,
        collected_cents: row.payments_cents,
      });
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Save failed.");
    }
  };

  const save = async () => {
    if (!editing) return;
    setSaving(true);
    setError(null);
    try {
      const extraCents = Math.round((parseFloat(edExtra) || 0) * 100);
      const collectedCents = Math.round((parseFloat(edCollected) || 0) * 100);
      await patchFinance(editing.tenant_id, month, {
        status: edStatus,
        collected_cents: collectedCents,
        adjustments: { extra_cost_cents: extraCents },
        note: edNote,
      });
      setEditing(null);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Save failed.");
    } finally {
      setSaving(false);
    }
  };

  const card = (label: string, value: string, ok = true, note?: string) => (
    <div className="panel p-4">
      <p className="text-[10px] font-bold uppercase tracking-[0.14em] text-ink/45">{label}</p>
      <p className={`mt-1 text-[22px] font-black tabular-nums ${ok ? "text-ink" : "text-red-700"}`}>{value}</p>
      {note ? <p className="mt-1 text-[10.5px] text-ink/40">{note}</p> : null}
    </div>
  );

  /** Received minus confirmed: what still needs a human decision. */
  const reconcile = (received: number, collected: number) => {
    const diff = received - collected;
    if (received <= 0 && collected <= 0) return null;
    if (diff > 0)
      return { label: `+${fmtDollars(diff)} unconfirmed`, cls: "bg-amber-50 text-amber-700 ring-1 ring-amber-200" };
    if (diff < 0)
      return { label: `${fmtDollars(diff)} over`, cls: "bg-red-50 text-red-700 ring-1 ring-red-200" };
    return { label: "settled", cls: "bg-emerald-50 text-emerald-700 ring-1 ring-emerald-200" };
  };
  const totalsGap = totals ? totals.payments_cents - totals.collected_cents : 0;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-[20px] font-bold text-ink">Financials</h1>
          <p className="mt-0.5 text-[12px] text-ink/50">
            Per-tenant monthly rows: plan price billed, real delivered cost, and what was collected.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <input
            type="month"
            value={month}
            onChange={(e) => { if (e.target.value) setMonth(e.target.value); }}
            className="h-9 rounded-[2px] border border-[var(--ui-line)] bg-white px-2.5 text-[12px] text-ink outline-none focus:border-deep-violet"
            aria-label="Month"
          />
          <button onClick={load} disabled={loading} className={`rounded-[2px] border border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-3 py-1.5 text-[11px] font-semibold text-ink/60 transition hover:border-deep-violet hover:text-deep-violet disabled:opacity-50 ${FOCUS_RING}`}>
            {loading ? "Loading…" : "Refresh"}
          </button>
        </div>
      </div>

      {error && (
        <p role="alert" className="rounded-[2px] border border-red-200 bg-red-50 px-3 py-2 text-[12px] font-medium text-red-700">{error}</p>
      )}

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-6">
        {card("Expected revenue", totals ? fmtDollars(totals.expected_revenue_cents) : "—")}
        {card("Received (auto)", totals ? fmtDollars(totals.payments_cents) : "—", true,
          "Cash from purchased terms")}
        {card("Recognized (earned)", totals ? fmtDollars(totals.recognized_cents) : "—", true,
          "Term spread by days")}
        {card("Collected (confirmed)", totals ? fmtDollars(totals.collected_cents) : "—", true,
          "Marked by an admin")}
        {card(
          "Unconfirmed",
          totals ? fmtDollars(totalsGap) : "—",
          totalsGap >= 0,
          totalsGap === 0 ? "Received = collected" : "Received − collected",
        )}
        {card("Infra + provider cost", totals ? fmtMicro(totals.infra_cost_micro) : "—")}
        {card("Margin (billed − cost)", totals ? fmtMicro(totals.margin_micro) : "—",
          (totals?.margin_micro ?? 0) >= 0)}
      </div>

      <WhatsAppSpendPanel />

      <div className="panel overflow-x-auto">
        <table className="w-full text-[12px]">
          <thead>
            <tr className="border-b border-[var(--ui-line)] text-left text-[11px] font-semibold uppercase tracking-wide text-ink/50">
              <th className="px-3 py-2">Tenant</th>
              <th className="px-3 py-2">Plan</th>
              <th className="px-3 py-2">Billed</th>
              <th className="px-3 py-2">Received</th>
              <th className="px-3 py-2">Recognized</th>
              <th className="px-3 py-2">Credits used</th>
              <th className="px-3 py-2">Actual cost</th>
              <th className="px-3 py-2">Collected</th>
              <th className="px-3 py-2">Status</th>
              <th className="px-3 py-2">Actions</th>
            </tr>
          </thead>
          <tbody>
            {loading ? (
              <tr><td colSpan={10} className="px-3 py-6 text-center text-ink/40">Loading…</td></tr>
            ) : items.length === 0 ? (
              <tr><td colSpan={10} className="px-3 py-6 text-center text-ink/40">No rows for this month.</td></tr>
            ) : (
              items.map((row) => (
                <tr key={`${row.tenant_id}-${row.month}`} className="border-b border-[var(--ui-line)] last:border-0">
                  <td className="px-3 py-2">
                    <button
                      type="button"
                      onClick={() =>
                        setDrawerTenant({ id: row.tenant_id, email: row.email })
                      }
                      title="Open this tenant's money"
                      className={`font-medium text-ink hover:text-deep-violet hover:underline ${FOCUS_RING}`}
                    >
                      {row.email ?? row.tenant_id}
                    </button>
                    <p className="font-mono text-[10px] text-ink/40">{row.tenant_id}</p>
                  </td>
                  <td className="px-3 py-2 text-ink/70">{row.plan_name ?? "—"}</td>
                  <td className="px-3 py-2 font-semibold tabular-nums text-ink">{fmtDollars(row.billed_cents)}</td>
                  <td className="px-3 py-2 tabular-nums">
                    {row.payments_cents > 0 ? (
                      <span className="font-semibold text-emerald-700">{fmtDollars(row.payments_cents)}</span>
                    ) : (
                      <span className="text-ink/35">—</span>
                    )}
                  </td>
                  <td className="px-3 py-2 text-ink/60 tabular-nums">{fmtDollars(row.recognized_cents)}</td>
                  <td className="px-3 py-2 text-ink/60 tabular-nums">{fmtDollars(row.credits_used_cents)}</td>
                  <td className="px-3 py-2 text-ink/60 tabular-nums">{fmtMicro(row.actual_cost_micro)}</td>
                  <td className="px-3 py-2 tabular-nums text-ink">
                    <span className="font-semibold">{fmtDollars(row.collected_cents)}</span>
                    {(() => {
                      const r = reconcile(row.payments_cents, row.collected_cents);
                      return r ? (
                        <span className={`ms-1.5 rounded-full px-1.5 py-0.5 text-[9.5px] font-bold ${r.cls}`}>
                          {r.label}
                        </span>
                      ) : null;
                    })()}
                  </td>
                  <td className="px-3 py-2">
                    <span className={`rounded-full px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide ${STATUS_CHIP[row.status]}`}>
                      {row.status}
                    </span>
                  </td>
                  <td className="px-3 py-2 whitespace-nowrap">
                    <button onClick={() => openEdit(row)} className="text-[11px] font-semibold text-deep-violet hover:underline">
                      Edit
                    </button>
                    {row.payments_cents > 0 && row.payments_cents !== row.collected_cents && (
                      <button
                        onClick={() => void acceptReceived(row)}
                        title={`Set collected to ${fmtDollars(row.payments_cents)} and mark ${
                          row.billed_cents > 0 && row.payments_cents >= row.billed_cents ? "paid" : "partial"
                        }`}
                        className="ms-2 text-[11px] font-semibold text-emerald-700 hover:underline"
                      >
                        Use received
                      </button>
                    )}
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {editing && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
          <button type="button" aria-label="Close" onClick={() => setEditing(null)} className={`absolute inset-0 bg-[var(--ui-scrim)] ${FOCUS_RING}`} />
          <div role="dialog" aria-modal="true" aria-labelledby="finance-title" className="panel relative w-full max-w-md p-5 bg-[var(--ui-surface-solid)]">
            <h2 id="finance-title" className="text-[13px] font-bold text-ink">
              {editing.email ?? editing.tenant_id} · {editing.month}
            </h2>
            <div className="mt-4 space-y-3">
              <div>
                <label className="mb-1 block text-[11px] font-medium text-ink/60">Payment status</label>
                <select value={edStatus} onChange={(e) => setEdStatus(e.target.value)}
                  className="w-full h-9 rounded-[2px] border border-[var(--ui-line)] bg-white px-2.5 text-[12px] text-ink outline-none focus:border-deep-violet">
                  <option value="unpaid">Unpaid</option>
                  <option value="paid">Paid</option>
                  <option value="partial">Partial</option>
                </select>
              </div>
              <div>
                <div className="mb-1 flex items-center justify-between gap-2">
                  <label className="block text-[11px] font-medium text-ink/60">Collected ($)</label>
                  {editing.payments_cents > 0 && (
                    <button
                      type="button"
                      onClick={() => {
                        setEdCollected((editing.payments_cents / 100).toFixed(2));
                        setEdStatus(
                          editing.billed_cents > 0 && editing.payments_cents >= editing.billed_cents
                            ? "paid"
                            : "partial",
                        );
                      }}
                      className="text-[10px] font-bold text-emerald-700 hover:underline"
                    >
                      Received {fmtDollars(editing.payments_cents)} · use
                    </button>
                  )}
                </div>
                <input value={edCollected} onChange={(e) => setEdCollected(e.target.value)} type="number" min="0" step="0.01"
                  className="w-full h-9 rounded-[2px] border border-[var(--ui-line)] bg-white px-2.5 text-[12px] text-ink outline-none focus:border-deep-violet" />
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-medium text-ink/60">Extra cost / adjustment ($)</label>
                <input value={edExtra} onChange={(e) => setEdExtra(e.target.value)} type="number" step="0.01"
                  className="w-full h-9 rounded-[2px] border border-[var(--ui-line)] bg-white px-2.5 text-[12px] text-ink outline-none focus:border-deep-violet" />
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-medium text-ink/60">Note</label>
                <textarea value={edNote} onChange={(e) => setEdNote(e.target.value)} rows={3} maxLength={1000}
                  className="w-full rounded-[2px] border border-[var(--ui-line)] bg-white px-2.5 py-2 text-[12px] text-ink outline-none focus:border-deep-violet" />
              </div>
            </div>
            <div className="mt-5 flex gap-2">
              <button onClick={save} disabled={saving} className={`rounded-[2px] bg-deep-violet px-4 py-2 text-[12px] font-bold text-white transition hover:bg-deep-violet/90 disabled:opacity-50 ${FOCUS_RING}`}>
                {saving ? "Saving…" : "Save"}
              </button>
              <button onClick={() => setEditing(null)} className={`rounded-[2px] border border-[var(--ui-line-strong)] px-4 py-2 text-[12px] font-semibold text-ink/60 transition hover:border-deep-violet hover:text-deep-violet ${FOCUS_RING}`}>
                Cancel
              </button>
            </div>
          </div>
        </div>
      )}

      {drawerTenant && (
        <TenantMoneyDrawer
          tenantId={drawerTenant.id}
          email={drawerTenant.email}
          onClose={() => setDrawerTenant(null)}
        />
      )}
    </div>
  );
}
