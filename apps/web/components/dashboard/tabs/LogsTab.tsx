"use client";

import { useEffect, useMemo, useState } from "react";

import { apiFetch } from "@/lib/api-rag";
import { useI18n } from "@/lib/i18n/I18nProvider";

function fill(s: string, vars: Record<string, string | number>): string {
  return Object.entries(vars).reduce(
    (out, [key, value]) => out.replaceAll(`{${key}}`, String(value)),
    s,
  );
}

interface LogsTabProps {
  channelSlug: string;
  channelName: string;
}

/** One row of the channel-level message history. */
interface ChannelMessage {
  id: string;
  direction: "inbound" | "outbound" | string;
  content: string;
  content_type: string;
  status: string;
  error: string | null;
  contact_name: string | null;
  contact_phone: string | null;
  created_at: string;
}

type LogRow = {
  id: string;
  type: "message" | "error";
  action: string;
  detail: string;
  time: string;
  status: "success" | "error";
};

function relativeTime(iso: string): string {
  const then = new Date(iso).getTime();
  if (!Number.isFinite(then)) return "";
  const minutes = Math.max(0, Math.floor((Date.now() - then) / 60_000));
  if (minutes < 1) return "now";
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  if (days < 7) return `${days}d ago`;
  return new Date(iso).toLocaleDateString();
}

function toRow(message: ChannelMessage): LogRow {
  const inbound = message.direction === "inbound";
  const failed = message.status === "failed" || !!message.error;
  const who = message.contact_name || message.contact_phone || "customer";
  const body = message.content?.trim() || `[${message.content_type}]`;
  return {
    id: message.id,
    type: failed ? "error" : "message",
    action: failed
      ? inbound
        ? "Inbound message failed"
        : "Delivery failed"
      : inbound
        ? "Message received"
        : "Message sent",
    detail: failed
      ? `${who} · ${message.error ?? body}`
      : `${who} · ${body.length > 90 ? `${body.slice(0, 90)}…` : body}`,
    time: relativeTime(message.created_at),
    status: failed ? "error" : "success",
  };
}

const typeIcons: Record<LogRow["type"], React.ReactNode> = {
  message: (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" className="h-4 w-4">
      <path d="M21 15a2 2 0 01-2 2H7l-4 4V5a2 2 0 012-2h14a2 2 0 012 2z" />
    </svg>
  ),
  error: (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" className="h-4 w-4">
      <circle cx="12" cy="12" r="10" />
      <line x1="15" y1="9" x2="9" y2="15" />
      <line x1="9" y1="9" x2="15" y2="15" />
    </svg>
  ),
};

const typeColors: Record<LogRow["type"], string> = {
  message: "bg-deep-violet/10 text-deep-violet",
  error: "bg-coral/10 text-coral",
};

export default function LogsTab({ channelSlug, channelName }: LogsTabProps) {
  const { t } = useI18n();
  const tb = t.channelHub.workspace.tab;
  const [messages, setMessages] = useState<ChannelMessage[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      setLoading(true);
      setError(null);
      try {
        const channels = (await apiFetch("/api/v1/channels?limit=100")) as {
          channels?: { id: string; platform: string }[];
        };
        const match = (channels?.channels ?? []).find((c) => c.platform === channelSlug);
        if (!match) {
          if (!cancelled) setMessages([]);
          return;
        }
        const data = (await apiFetch(
          `/api/v1/channels/${match.id}/messages?limit=100`,
        )) as { messages?: ChannelMessage[] };
        if (!cancelled) setMessages(data?.messages ?? []);
      } catch (e) {
        if (!cancelled) setError(e instanceof Error ? e.message : "Could not load the activity log.");
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [channelSlug]);

  const rows = useMemo(() => messages.map(toRow), [messages]);

  /** Real export of what the table shows (no invented rows). */
  const exportCsv = () => {
    const header = "time,direction,status,contact,content\n";
    const body = messages
      .map((m) =>
        [
          m.created_at,
          m.direction,
          m.status,
          (m.contact_name || m.contact_phone || "").replaceAll(",", " "),
          (m.content || "").replaceAll('"', '""').replaceAll("\n", " "),
        ]
          .map((value) => `"${value}"`)
          .join(","),
      )
      .join("\n");
    const blob = new Blob([header + body], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "channel-activity.csv";
    link.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="p-4 sm:p-6">
      <div className="mx-auto max-w-3xl space-y-6">
        <section>
          <div className="mb-4 flex flex-wrap items-start justify-between gap-2">
            <div>
              <h2 className="mb-1 text-[15px] font-bold text-ink">{tb.activityLog}</h2>
              <p className="text-[13px] text-ink/60">{fill(tb.activityLogSub, { name: channelName })}</p>
            </div>
            <button
              onClick={exportCsv}
              disabled={messages.length === 0}
              className="rounded-lg border-2 border-ink/10 px-3 py-1.5 text-[11px] font-semibold text-ink/60 transition hover:bg-ink/[0.03] disabled:opacity-40"
            >
              {tb.exportBtn}
            </button>
          </div>

          {loading ? (
            <p className="rounded-lg px-3 py-6 text-center text-[12px] text-ink/40">
              {t.common.loading}
            </p>
          ) : error ? (
            <p role="alert" className="rounded-[8px] border border-red-200 bg-red-50 px-3 py-2 text-[12px] font-medium text-red-700">
              {error}
            </p>
          ) : rows.length === 0 ? (
            <p className="rounded-lg px-3 py-6 text-center text-[12px] text-ink/40">
              {tb.noData}
            </p>
          ) : (
            <div className="space-y-1">
              {rows.map((log) => (
                <div
                  key={log.id}
                  className="flex items-start gap-3 rounded-lg px-3 py-3 transition hover:bg-white/60"
                >
                  <div className={`mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg ${typeColors[log.type]}`}>
                    {typeIcons[log.type]}
                  </div>

                  <div className="flex-1 min-w-0">
                    <div className="flex items-center gap-2">
                      <span className="text-[13px] font-semibold text-ink">{log.action}</span>
                      <span className={`rounded-full px-1.5 py-0.5 text-[9px] font-bold ${
                        log.status === "success"
                          ? "bg-emerald-100 text-emerald-700"
                          : "bg-coral/10 text-coral"
                      }`}>
                        {log.status}
                      </span>
                    </div>
                    <p className="truncate text-[11px] text-ink/50" title={log.detail}>{log.detail}</p>
                  </div>

                  <span className="shrink-0 text-[10px] text-ink/35">{log.time}</span>
                </div>
              ))}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
