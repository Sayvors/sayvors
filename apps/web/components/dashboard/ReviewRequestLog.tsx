"use client";

import { useCallback, useEffect, useState } from "react";
import {
  cancelReviewRequest,
  fetchReviewRequests,
  retryFailedReviewRequests,
  retryReviewRequest,
  type ReviewRequestItem,
  type ReviewRequestList,
} from "@/lib/api-analytics";
import { copyToClipboard } from "@/lib/clipboard";
import PlanRequiredCard from "@/components/billing/PlanRequiredCard";
import { useFeatureEnabled } from "@/lib/use-feature";
import { useI18n } from "@/lib/i18n/I18nProvider";

function fill(s: string, vars: Record<string, string | number>): string {
  return Object.entries(vars).reduce(
    (out, [key, value]) => out.replaceAll(`{${key}}`, String(value)),
    s,
  );
}

const STATUS_STYLE: Record<string, string> = {
  queued: "bg-amber-100 text-amber-700",
  sent: "bg-emerald-100 text-emerald-700",
  delivered: "bg-emerald-100 text-emerald-700",
  clicked: "bg-sky-100 text-sky-700",
  reviewed: "bg-deep-violet/10 text-deep-violet",
  failed: "bg-red-50 text-red-600",
  cancelled: "bg-ink/10 text-ink/65",
};

const PAGE = 25;

export default function ReviewRequestLog() {
  const { t, locale } = useI18n();
  const l = t.reviews.log;
  const reviewRequestsAllowed = useFeatureEnabled("review_requests");
  const dateLocale = locale === "ar" ? "ar-SA-u-nu-latn" : "en-US";
  const fmt = (n: number) => new Intl.NumberFormat(dateLocale).format(n);
  const [data, setData] = useState<ReviewRequestList | null>(null);
  const [status, setStatus] = useState("");
  const [channel, setChannel] = useState("");
  const [q, setQ] = useState("");
  const [offset, setOffset] = useState(0);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);

  const load = useCallback(async () => {
    setBusy(true);
    try {
      const res = await fetchReviewRequests({
        status: status || undefined,
        channel: channel || undefined,
        q: q.trim() || undefined,
        limit: PAGE,
        offset,
      });
      setData(res);
    } catch {
      setMessage(l.loadFailed);
    } finally {
      setBusy(false);
    }
  }, [status, channel, q, offset]);

  useEffect(() => {
    void load();
  }, [load]);

  const copyRequestLink = async (id: string, link: string) => {
    const ok = await copyToClipboard(link);
    if (ok) {
      setCopiedId(id);
      window.setTimeout(() => setCopiedId(null), 1600);
    } else {
      setMessage(l.copyFailed);
    }
  };

  const retryOne = async (row: ReviewRequestItem) => {
    setMessage(null);
    try {
      await retryReviewRequest(row.id);
      await load();
    } catch (e) {
      setMessage(e instanceof Error ? e.message.slice(0, 160) : l.retryFailed);
    }
  };

  const retryAll = async () => {
    setMessage(null);
    try {
      const res = await retryFailedReviewRequests();
      setMessage(res.retried === 1 ? l.retriedOne : fill(l.retriedN, { n: fmt(res.retried) }));
      await load();
    } catch (e) {
      setMessage(e instanceof Error ? e.message.slice(0, 160) : l.retryFailed);
    }
  };

  const cancelOne = async (row: ReviewRequestItem) => {
    setMessage(null);
    try {
      await cancelReviewRequest(row.id);
      await load();
    } catch (e) {
      setMessage(e instanceof Error ? e.message.slice(0, 160) : l.cancelFailed);
    }
  };

  const counts = data?.counts ?? {};
  const failed = counts.failed ?? 0;

  if (reviewRequestsAllowed === false) {
    return <PlanRequiredCard feature="review_requests" />;
  }

  return (
    <section className="rounded-[8px] border border-ink/[0.06] bg-white p-5 dark:border-fog/[0.08] dark:bg-ink">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h3 className="text-[14px] font-bold text-ink dark:text-fog">{l.title}</h3>
          <p className="mt-0.5 text-[11px] text-ink/65 dark:text-fog/65">
            {l.body}
          </p>
        </div>
        {failed > 0 && (
          <button
            onClick={() => void retryAll()}
            disabled={busy}
            className="rounded-lg bg-red-500 px-3 py-1.5 text-[11px] font-bold text-white transition hover:bg-red-600 disabled:opacity-50"
          >
            {fill(l.retryAll, { n: fmt(failed) })}
          </button>
        )}
      </div>

      <div className="mt-3 flex flex-wrap gap-1.5">
        {(["queued", "sent", "clicked", "reviewed", "failed", "cancelled"] as const).map((s) => (
          <button
            key={s}
            onClick={() => { setStatus(status === s ? "" : s); setOffset(0); }}
            aria-pressed={status === s}
            className={`rounded-full px-2.5 py-1 text-[10px] font-bold capitalize transition ${
              status === s ? "bg-ink text-white dark:bg-fog dark:text-ink" : "bg-ink/[0.05] text-ink/60 dark:bg-fog/[0.08] dark:text-fog/60"
            }`}
          >
            {l.status[s]} {counts[s] ? `(${fmt(counts[s])})` : ""}
          </button>
        ))}
      </div>

      <div className="mt-3 flex flex-wrap gap-2">
        <select
          value={channel}
          onChange={(e) => { setChannel(e.target.value); setOffset(0); }}
          className="rounded-[8px] border border-ink/[0.08] bg-white px-3 py-2 text-[12px] text-ink dark:border-fog/[0.1] dark:bg-ink dark:text-fog"
        >
          <option value="">{l.allChannels}</option>
          <option value="email">{l.channels.email}</option>
          <option value="whatsapp">{l.channels.whatsapp}</option>
          <option value="instagram">{l.channels.instagram}</option>
          <option value="facebook">{l.channels.facebook}</option>
          <option value="in_person">{l.channels.in_person}</option>
        </select>
        <input
          value={q}
          onChange={(e) => { setQ(e.target.value); setOffset(0); }}
          placeholder={l.searchPh}
          className="min-w-[180px] flex-1 rounded-[8px] border border-ink/[0.08] bg-white px-3 py-2 text-[12px] text-ink dark:border-fog/[0.1] dark:bg-ink dark:text-fog"
        />
      </div>

      {message && <p className="mt-2 text-[11px] text-ink/60 dark:text-fog/60">{message}</p>}

      {data?.items.some(
        (r) => r.status === "failed" && r.channel === "whatsapp" && /24|template|window/i.test(r.error ?? "")
      ) && (
        <p className="mt-2 rounded-lg border border-amber-300/60 bg-amber-50 px-2.5 py-2 text-[10px] leading-relaxed text-amber-800 dark:border-amber-500/30 dark:bg-amber-500/10 dark:text-amber-300">
          {l.windowNote}
        </p>
      )}

      <div className="mt-3 overflow-x-auto">
        <table className="w-full text-left text-[11px]">
          <thead className="border-b border-ink/[0.06] text-[10px] uppercase tracking-wide text-ink/65 dark:border-fog/[0.08] dark:text-fog/65">
            <tr>
              <th className="px-2 py-1.5">{l.thContact}</th>
              <th className="px-2 py-1.5">{l.thChannel}</th>
              <th className="px-2 py-1.5">{l.thStatus}</th>
              <th className="px-2 py-1.5">{l.thSent}</th>
              <th className="px-2 py-1.5">{l.thDetail}</th>
              <th className="px-2 py-1.5 text-right">{l.thAction}</th>
            </tr>
          </thead>
          <tbody>
            {!data || data.items.length === 0 ? (
              <tr><td colSpan={6} className="px-2 py-8 text-center text-ink/65 dark:text-fog/65">{busy ? l.loading : l.empty}</td></tr>
            ) : (
              data.items.map((r) => (
                <tr key={r.id} className="border-b border-ink/[0.04] last:border-0 dark:border-fog/[0.06]">
                  <td className="px-2 py-2">
                    <span className="block truncate text-ink dark:text-fog">{r.contact_name || r.contact || "-"}</span>
                    {r.contact_name && r.contact && <span className="block truncate text-[10px] text-ink/65 dark:text-fog/65">{r.contact}</span>}
                  </td>
                  <td className="px-2 py-2 capitalize text-ink/60 dark:text-fog/60">{l.channels[r.channel as keyof typeof l.channels] ?? r.channel.replace(/_/g, " ")}</td>
                  <td className="px-2 py-2">
                    <span className={`rounded-full px-2 py-0.5 text-[10px] font-bold capitalize ${STATUS_STYLE[r.status] ?? "bg-ink/10 text-ink/65"}`}>
                      {l.status[r.status as keyof typeof l.status] ?? r.status}
                    </span>
                  </td>
                  <td className="px-2 py-2 text-[10px] text-ink/65 dark:text-fog/65">
                    {new Date(r.sent_at).toLocaleString(dateLocale)}
                  </td>
                  <td className="max-w-[220px] px-2 py-2 text-[10px] text-ink/65 dark:text-fog/65">
                    {r.status === "failed" ? (
                      <span className="text-red-600" title={r.error ?? ""}>{r.error ?? l.sendFailedDetail}</span>
                    ) : r.clicked_at ? (
                      fill(l.clickedOn, { date: new Date(r.clicked_at).toLocaleDateString(dateLocale) })
                    ) : (
                      r.sent_via ?? "-"
                    )}
                  </td>
                  <td className="px-2 py-2 text-right">
                    {r.status === "failed" && (
                      <button onClick={() => void retryOne(r)} className="text-[10px] font-bold text-deep-violet hover:underline">
                        {l.retry}
                      </button>
                    )}
                    {r.status === "queued" && (
                      <button onClick={() => void cancelOne(r)} className="text-[10px] font-bold text-ink/65 hover:underline dark:text-fog/65">
                        {l.cancel}
                      </button>
                    )}
                    {r.link && (r.status === "sent" || r.status === "clicked") && (
                      <>
                        <a href={r.link} target="_blank" rel="noreferrer" className="ml-2 text-[10px] font-bold text-deep-violet hover:underline">
                          {l.link}
                        </a>
                        <button
                          type="button"
                          onClick={() => void copyRequestLink(r.id, r.link!)}
                          className="ml-2 text-[10px] font-bold text-ink/65 hover:underline dark:text-fog/65"
                        >
                          {copiedId === r.id ? l.copied : l.copyLink}
                        </button>
                      </>
                    )}
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      <div className="mt-3 flex items-center justify-between">
        <button
          onClick={() => setOffset(Math.max(0, offset - PAGE))}
          disabled={offset === 0 || busy}
          className="rounded-lg border border-ink/[0.08] px-3 py-1.5 text-[11px] font-semibold text-ink/70 disabled:opacity-40 dark:border-fog/[0.1] dark:text-fog/70"
        >
          {l.prev}
        </button>
        <span className="text-[10px] text-ink/65 dark:text-fog/65">
          {data ? fill(l.range, { a: fmt(Math.min(offset + 1, data.total)), b: fmt(Math.min(offset + PAGE, data.total)), total: fmt(data.total) }) : ""}
        </span>
        <button
          onClick={() => setOffset(offset + PAGE)}
          disabled={!data || offset + PAGE >= data.total || busy}
          className="rounded-lg border border-ink/[0.08] px-3 py-1.5 text-[11px] font-semibold text-ink/70 disabled:opacity-40 dark:border-fog/[0.1] dark:text-fog/70"
        >
          {l.next}
        </button>
      </div>
    </section>
  );
}
