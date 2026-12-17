"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  fetchMetaFailedEvents,
  replayMetaEvents,
  type MetaFailedEvent,
} from "@/lib/admin-api";

const FOCUS =
  "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-deep-violet";
type StatusFilter = "all" | "dead" | "ambiguous";

export default function MetaEventsPage() {
  const [status, setStatus] = useState<StatusFilter>("all");
  const [events, setEvents] = useState<MetaFailedEvent[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setEvents(
        await fetchMetaFailedEvents(status === "all" ? undefined : status),
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load Meta events.");
    } finally {
      setLoading(false);
    }
  }, [status]);

  useEffect(() => {
    void load();
  }, [load]);

  const counts = useMemo(
    () => ({
      dead: events.filter((e) => e.status === "dead").length,
      ambiguous: events.filter((e) => e.status === "ambiguous").length,
    }),
    [events],
  );

  const replay = async (ids?: string[]) => {
    const key = ids?.[0] ?? "all";
    setBusy(key);
    setError(null);
    setNotice(null);
    try {
      const result = await replayMetaEvents(ids, 20);
      setNotice(
        `Replayed ${result.replayed} event${result.replayed === 1 ? "" : "s"}` +
          (result.skipped ? ` (${result.skipped} skipped)` : "") +
          ".",
      );
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not replay events.");
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <h1 className="text-[18px] font-bold tracking-tight text-ink">
            Meta DM events
          </h1>
          <p className="mt-0.5 text-[12px] text-ink/45">
            Dead or ambiguous message.received events. Replaying re-enqueues
            the stored payload through the idempotent consumer path (bounded,
            one replay per event).
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {(["all", "dead", "ambiguous"] as const).map((option) => (
            <button
              key={option}
              type="button"
              onClick={() => setStatus(option)}
              className={`h-9 rounded-[2px] px-3 text-[12px] font-semibold capitalize ${
                status === option
                  ? "bg-deep-violet text-white"
                  : "border border-[var(--ui-line)] bg-[var(--ui-surface)] text-ink"
              } ${FOCUS}`}
            >
              {option}
              {option === "dead"
                ? ` (${counts.dead})`
                : option === "ambiguous"
                  ? ` (${counts.ambiguous})`
                  : ""}
            </button>
          ))}
          <button
            type="button"
            onClick={() => void load()}
            disabled={loading}
            className={`h-9 rounded-[2px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3 text-[12px] font-semibold text-ink disabled:opacity-50 ${FOCUS}`}
          >
            {loading ? "Refreshing..." : "Refresh"}
          </button>
          <button
            type="button"
            onClick={() => void replay()}
            disabled={busy !== null || events.length === 0}
            className={`h-9 rounded-[2px] bg-deep-violet px-3 text-[12px] font-bold text-white disabled:opacity-40 ${FOCUS}`}
          >
            {busy === "all" ? "Replaying..." : "Replay oldest 20"}
          </button>
        </div>
      </div>

      {error && (
        <div
          role="alert"
          className="rounded-[2px] border border-red-200 bg-red-50 p-3 text-[12px] text-red-800"
        >
          {error}
        </div>
      )}
      {notice && (
        <div
          role="status"
          className="rounded-[2px] border border-emerald-200 bg-emerald-50 p-3 text-[12px] text-emerald-800"
        >
          {notice}
        </div>
      )}

      <section className="panel p-4">
        <div className="flex items-baseline justify-between">
          <h2 className="text-[14px] font-bold text-ink">Failed deliveries</h2>
          <span className="text-[10.5px] text-ink/40">
            {events.length} shown · max 100
          </span>
        </div>
        {events.length === 0 ? (
          <p className="mt-3 text-[12px] text-ink/45">
            {loading ? "Loading..." : "No dead or ambiguous message events."}
          </p>
        ) : (
          <ul className="mt-3 space-y-2">
            {events.map((event) => (
              <li
                key={event.id}
                className="flex flex-wrap items-start justify-between gap-2 rounded-[2px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3 py-2"
              >
                <div className="min-w-0 flex-1">
                  <p className="truncate text-[12px] font-semibold text-ink">
                    {event.provider || "unknown"} ·{" "}
                    {event.external_event_id || event.id}
                  </p>
                  <p className="truncate text-[11px] text-ink/45">
                    {event.status} · tenant {event.tenant_id || "unknown"} ·
                    asset {event.external_asset_id || "unknown"} ·{" "}
                    {event.attempts} attempt{event.attempts === 1 ? "" : "s"}
                    {event.created_at
                      ? ` · ${new Date(event.created_at).toLocaleString()}`
                      : ""}
                  </p>
                  {event.last_error && (
                    <p
                      className="mt-0.5 truncate text-[10.5px] text-red-700"
                      title={event.last_error}
                    >
                      {event.last_error}
                    </p>
                  )}
                </div>
                <button
                  type="button"
                  onClick={() => void replay([event.id])}
                  disabled={busy !== null}
                  className={`h-8 shrink-0 rounded-[2px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3 text-[11.5px] font-semibold text-ink disabled:opacity-40 ${FOCUS}`}
                >
                  {busy === event.id ? "Replaying..." : "Replay"}
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
