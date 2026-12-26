"use client";

import { useCallback, useEffect, useState } from "react";

import { fetchAuditRequests, type AdminAuditRequest } from "@/lib/admin-api";

const FOCUS =
  "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-deep-violet";
const PAGE_SIZE = 50;

function fmtDate(value: string | null): string {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "—" : date.toLocaleString();
}

export default function AuditRequestsPage() {
  const [items, setItems] = useState<AdminAuditRequest[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [query, setQuery] = useState("");
  const [appliedQuery, setAppliedQuery] = useState("");
  const [status, setStatus] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await fetchAuditRequests(PAGE_SIZE, offset, appliedQuery, status);
      setItems(data.items);
      setTotal(data.total);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load audit requests.");
    } finally {
      setLoading(false);
    }
  }, [offset, appliedQuery, status]);

  useEffect(() => {
    const timer = window.setTimeout(() => void load(), 0);
    return () => window.clearTimeout(timer);
  }, [load]);

  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-[18px] font-bold tracking-tight text-ink">Audit requests</h1>
        <p className="mt-0.5 text-[12px] text-ink/45">
          Leads delivered by the website audit form webhook. The audit job and PDF
          email report will attach to these rows next.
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
              <option value="queued">queued</option>
              <option value="auditing">auditing</option>
              <option value="reported">reported</option>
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
          <table className="w-full min-w-[980px] text-left text-[11.5px]">
            <thead>
              <tr className="border-b border-[var(--ui-line)] text-[10px] uppercase tracking-[0.08em] text-ink/40">
                <th className="py-2 pr-3 font-bold">Name</th>
                <th className="py-2 pr-3 font-bold">Email</th>
                <th className="py-2 pr-3 font-bold">Mobile</th>
                <th className="py-2 pr-3 font-bold">Locale</th>
                <th className="py-2 pr-3 font-bold">Business</th>
                <th className="py-2 pr-3 font-bold">Source</th>
                <th className="py-2 pr-3 font-bold">Status</th>
                <th className="py-2 font-bold">Received</th>
              </tr>
            </thead>
            <tbody>
              {!loading && items.length === 0 ? (
                <tr>
                  <td colSpan={8} className="py-10 text-center text-[12px] text-ink/40">
                    No audit requests yet.
                  </td>
                </tr>
              ) : (
                items.map((row) => (
                  <tr
                    key={row.id}
                    className="border-b border-[var(--ui-line)]/60 align-top last:border-0"
                  >
                    <td className="py-2 pr-3 font-semibold text-ink">{row.name}</td>
                    <td className="py-2 pr-3">
                      <a
                        href={`mailto:${row.email}`}
                        className="font-mono text-[11px] text-deep-violet hover:underline"
                      >
                        {row.email}
                      </a>
                    </td>
                    <td className="py-2 pr-3 font-mono text-[11px] text-ink/70">
                      <a href={`tel:${row.mobile}`} className="hover:underline">
                        {row.mobile}
                      </a>
                    </td>
                    <td className="py-2 pr-3 uppercase text-ink/60">{row.locale}</td>
                    <td className="max-w-[230px] py-2 pr-3 text-ink/65">
                      {row.no_business_yet ? (
                        <span className="rounded-full bg-amber-50 px-1.5 py-0.5 text-[9.5px] font-bold text-amber-700">
                          No business yet
                        </span>
                      ) : row.place_id ? (
                        <span className="break-all font-mono text-[10.5px]">{row.place_id}</span>
                      ) : (
                        <span className="text-ink/40">—</span>
                      )}
                      {row.gmaps_link && /^https?:\/\//.test(row.gmaps_link) && (
                        <a
                          href={row.gmaps_link}
                          target="_blank"
                          rel="noreferrer"
                          className="mt-0.5 block text-[10.5px] font-semibold text-deep-violet hover:underline"
                        >
                          Google Maps link →
                        </a>
                      )}
                    </td>
                    <td className="max-w-[180px] py-2 pr-3 text-ink/50">
                      <p className="truncate" title={row.source_page ?? ""}>
                        {row.source_page || "—"}
                      </p>
                      {row.source_ip && (
                        <p className="font-mono text-[10px] text-ink/35">{row.source_ip}</p>
                      )}
                    </td>
                    <td className="py-2 pr-3">
                      <span className="rounded-full bg-sky-50 px-1.5 py-0.5 text-[9.5px] font-bold text-sky-700">
                        {row.status}
                      </span>
                    </td>
                    <td className="whitespace-nowrap py-2 text-ink/50">
                      {fmtDate(row.received_at || row.created_at)}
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
