"use client";

import { useCallback, useEffect, useState } from "react";

import {
  downloadAuditReport,
  fetchAuditRequests,
  resendAuditReport,
  runAuditRequest,
  type AdminAuditRequest,
} from "@/lib/admin-api";

const FOCUS =
  "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-deep-violet";
const PAGE_SIZE = 50;

function fmtDate(value: string | null): string {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "—" : date.toLocaleString();
}

function statusStyle(status: string): string {
  switch (status) {
    case "emailed":
      return "bg-emerald-50 text-emerald-700";
    case "report_ready":
      return "bg-sky-50 text-sky-700";
    case "auditing":
    case "queued":
      return "bg-violet-50 text-violet-700";
    case "failed":
      return "bg-red-50 text-red-700";
    default:
      return "bg-slate-100 text-slate-600";
  }
}

const ACTION_BUTTON =
  "h-7 rounded-[2px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2 text-[10.5px] font-semibold text-ink transition hover:bg-[var(--ui-sunken)] disabled:opacity-40";

export default function AuditRequestsPage() {
  const [items, setItems] = useState<AdminAuditRequest[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [query, setQuery] = useState("");
  const [appliedQuery, setAppliedQuery] = useState("");
  const [status, setStatus] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);

  const load = useCallback(
    async (silent = false) => {
      if (!silent) setLoading(true);
      if (!silent) setError(null);
      try {
        const data = await fetchAuditRequests(PAGE_SIZE, offset, appliedQuery, status);
        setItems(data.items);
        setTotal(data.total);
      } catch (e) {
        if (!silent) {
          setError(e instanceof Error ? e.message : "Could not load audit requests.");
        }
      } finally {
        if (!silent) setLoading(false);
      }
    },
    [offset, appliedQuery, status],
  );

  useEffect(() => {
    const timer = window.setTimeout(() => void load(), 0);
    return () => window.clearTimeout(timer);
  }, [load]);

  useEffect(() => {
    const timer = window.setInterval(() => {
      if (!document.hidden) void load(true);
    }, 15_000);
    return () => window.clearInterval(timer);
  }, [load]);

  const runAction = async (id: string, action: "run" | "resend" | "download") => {
    setBusyId(id);
    setError(null);
    setNotice(null);
    try {
      if (action === "download") {
        await downloadAuditReport(id);
      } else if (action === "run") {
        await runAuditRequest(id);
        setNotice("Audit queued. The worker will pick it up shortly.");
        await load(true);
      } else {
        const result = await resendAuditReport(id);
        setNotice(
          result.email_queued
            ? `Report email re-queued to ${result.email}.`
            : "Report email was not queued (recipient suppressed).",
        );
        await load(true);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "Action failed.");
    } finally {
      setBusyId(null);
    }
  };

  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-[18px] font-bold tracking-tight text-ink">Audit requests</h1>
        <p className="mt-0.5 text-[12px] text-ink/45">
          Leads from the website audit form. The worker audits Google profile data and
          website basics, generates the PDF and queues the report email automatically.
        </p>
      </div>

      {error && (
        <div
          role="alert"
          className="rounded-[2px] border border-red-200 bg-red-50 p-3 text-[12px] text-red-800"
        >
          {error}{" "}
          <button
            type="button"
            onClick={() => void load()}
            className={`font-bold underline ${FOCUS}`}
          >
            Try again
          </button>
        </div>
      )}
      {notice && (
        <div className="rounded-[2px] border border-sky-200 bg-sky-50 p-3 text-[12px] text-sky-800">
          {notice}
        </div>
      )}

      <section className="panel p-4">
        <div className="flex flex-wrap items-center gap-2">
          <form
            className="flex flex-wrap items-center gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              setOffset(0);
              setAppliedQuery(query.trim());
            }}
          >
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search name, email, mobile, place id"
              aria-label="Search audit requests"
              className="h-9 w-full max-w-xs rounded-[2px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2 text-[12px] text-ink"
            />
            <select
              value={status}
              onChange={(e) => {
                setStatus(e.target.value);
                setOffset(0);
              }}
              aria-label="Filter by status"
              className="h-9 rounded-[2px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2 text-[12px] text-ink"
            >
              <option value="">All statuses</option>
              <option value="received">received</option>
              <option value="auditing">auditing</option>
              <option value="report_ready">report_ready</option>
              <option value="emailed">emailed</option>
              <option value="failed">failed</option>
            </select>
            <button
              type="submit"
              className={`h-9 rounded-[2px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3 text-[12px] font-semibold text-ink ${FOCUS}`}
            >
              Search
            </button>
          </form>
          <button
            type="button"
            onClick={() => void load()}
            disabled={loading}
            className={`h-9 rounded-[2px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3 text-[12px] font-semibold text-ink disabled:opacity-50 ${FOCUS}`}
          >
            {loading ? "Refreshing…" : "Refresh"}
          </button>
          <span className="text-[10.5px] text-ink/40">
            {loading ? "Loading…" : `${total.toLocaleString()} lead(s)`}
          </span>
        </div>

        <div className="mt-3 overflow-x-auto">
          <table className="w-full min-w-[1250px] text-left text-[11.5px]">
            <thead>
              <tr className="border-b border-[var(--ui-line)] text-[10px] uppercase tracking-[0.08em] text-ink/40">
                <th className="py-2 pr-3 font-bold">Lead</th>
                <th className="py-2 pr-3 font-bold">Contact</th>
                <th className="py-2 pr-3 font-bold">Business</th>
                <th className="py-2 pr-3 font-bold">Audit</th>
                <th className="py-2 pr-3 font-bold">Email</th>
                <th className="py-2 pr-3 font-bold">Received</th>
                <th className="py-2 font-bold">Actions</th>
              </tr>
            </thead>
            <tbody>
              {!loading && items.length === 0 ? (
                <tr>
                  <td colSpan={7} className="py-10 text-center text-[12px] text-ink/40">
                    No audit requests yet.
                  </td>
                </tr>
              ) : (
                items.map((row) => (
                  <tr
                    key={row.id}
                    className="border-b border-[var(--ui-line)]/60 align-top last:border-0"
                  >
                    <td className="max-w-[170px] py-2 pr-3">
                      <p className="font-semibold text-ink">{row.name}</p>
                      <p className="mt-0.5 font-mono text-[9.5px] text-ink/35">
                        {row.id.slice(0, 8)} · {row.locale}
                      </p>
                    </td>
                    <td className="py-2 pr-3">
                      <a
                        href={`mailto:${row.email}`}
                        className="block max-w-[190px] truncate font-mono text-[11px] text-deep-violet hover:underline"
                      >
                        {row.email}
                      </a>
                      <a
                        href={`tel:${row.mobile}`}
                        className="mt-0.5 block font-mono text-[10.5px] text-ink/60 hover:underline"
                      >
                        {row.mobile}
                      </a>
                    </td>
                    <td className="max-w-[220px] py-2 pr-3 text-ink/65">
                      {row.business_name && (
                        <p className="font-semibold text-ink">{row.business_name}</p>
                      )}
                      {row.no_business_yet ? (
                        <span className="mt-0.5 inline-block rounded-full bg-amber-50 px-1.5 py-0.5 text-[9.5px] font-bold text-amber-700">
                          No business yet
                        </span>
                      ) : row.place_id ? (
                        <span className="mt-0.5 block break-all font-mono text-[10px]">
                          {row.place_id}
                        </span>
                      ) : (
                        <span className="text-ink/40">—</span>
                      )}
                      {row.gmaps_link && /^https?:\/\//.test(row.gmaps_link) && (
                        <a
                          href={row.gmaps_link}
                          target="_blank"
                          rel="noreferrer"
                          className="mt-0.5 block text-[10px] font-semibold text-deep-violet hover:underline"
                        >
                          Google Maps link →
                        </a>
                      )}
                    </td>
                    <td className="py-2 pr-3">
                      <span
                        className={`inline-block rounded-full px-1.5 py-0.5 text-[9.5px] font-bold ${statusStyle(row.status)}`}
                      >
                        {row.status}
                      </span>
                      {row.score !== null && row.score !== undefined && (
                        <p className="mt-1 text-[10.5px] font-bold text-ink">
                          {row.score}/100 {row.grade ? `· ${row.grade}` : ""}
                        </p>
                      )}
                      {row.attempts > 0 && (
                        <p className="mt-0.5 text-[9.5px] text-ink/40">
                          attempt {row.attempts}
                          {row.report_generated_at
                            ? ` · report ${fmtDate(row.report_generated_at)}`
                            : ""}
                        </p>
                      )}
                      {row.last_error && (
                        <p
                          className="mt-1 max-w-[220px] break-words text-[10px] text-red-700"
                          title={row.last_error}
                        >
                          {row.last_error}
                        </p>
                      )}
                    </td>
                    <td className="py-2 pr-3">
                      <span className="rounded-full bg-slate-100 px-1.5 py-0.5 text-[9.5px] font-bold text-slate-600">
                        {row.email_status || "pending"}
                      </span>
                      {row.emailed_at && (
                        <p className="mt-1 text-[9.5px] text-ink/40">
                          {fmtDate(row.emailed_at)}
                        </p>
                      )}
                      {row.email_error && (
                        <p className="mt-1 max-w-[160px] break-words text-[10px] text-red-700">
                          {row.email_error}
                        </p>
                      )}
                    </td>
                    <td className="whitespace-nowrap py-2 pr-3 text-ink/50">
                      {fmtDate(row.received_at || row.created_at)}
                      {row.source_page && (
                        <p className="mt-0.5 max-w-[110px] truncate text-[9.5px] text-ink/35">
                          {row.source_page}
                        </p>
                      )}
                    </td>
                    <td className="py-2">
                      <div className="flex flex-wrap gap-1.5">
                        <button
                          type="button"
                          disabled={busyId === row.id}
                          onClick={() => void runAction(row.id, "run")}
                          className={`${ACTION_BUTTON} ${FOCUS}`}
                        >
                          {row.status === "failed" || row.status === "emailed"
                            ? "Run again"
                            : row.attempts > 0
                              ? "Re-run"
                              : "Queue audit"}
                        </button>
                        {row.has_report && (
                          <button
                            type="button"
                            disabled={busyId === row.id}
                            onClick={() => void runAction(row.id, "download")}
                            className={`${ACTION_BUTTON} ${FOCUS}`}
                          >
                            Download PDF
                          </button>
                        )}
                        {row.has_report && (
                          <button
                            type="button"
                            disabled={busyId === row.id}
                            onClick={() => void runAction(row.id, "resend")}
                            className={`${ACTION_BUTTON} ${FOCUS}`}
                          >
                            Resend email
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>

        {pages > 1 && (
          <div className="mt-4 flex items-center justify-between">
            <button
              type="button"
              onClick={() => setOffset((o) => Math.max(0, o - PAGE_SIZE))}
              disabled={offset === 0}
              className={`rounded-[2px] px-3 py-1.5 text-[11px] font-semibold text-deep-violet transition enabled:hover:bg-deep-violet/[0.06] disabled:opacity-30 ${FOCUS}`}
            >
              Previous
            </button>
            <span className="text-[11px] text-ink/40">
              Page {Math.floor(offset / PAGE_SIZE) + 1} of {pages}
            </span>
            <button
              type="button"
              onClick={() => setOffset((o) => o + PAGE_SIZE)}
              disabled={offset + PAGE_SIZE >= total}
              className={`rounded-[2px] px-3 py-1.5 text-[11px] font-semibold text-deep-violet transition enabled:hover:bg-deep-violet/[0.06] disabled:opacity-30 ${FOCUS}`}
            >
              Next
            </button>
          </div>
        )}
      </section>
    </div>
  );
}
