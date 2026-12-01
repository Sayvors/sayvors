"use client";

import { useCallback, useEffect, useState } from "react";
import {
  fetchBenchmarkConfig,
  saveBenchmarkConfig,
  type BenchmarkConfig,
  type BenchmarkWindowDays,
} from "@/lib/admin-api";

const FOCUS = "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-deep-violet";
const WINDOW_LABELS: Record<BenchmarkWindowDays, string> = {
  30: "Last 30 days",
  60: "Last 60 days",
  90: "Last 90 days",
  365: "Last 12 months",
};

function windowLabel(days: number): string {
  return WINDOW_LABELS[days as BenchmarkWindowDays] ?? `Last ${days} days`;
}

export default function BenchmarkOperationsPage() {
  const [config, setConfig] = useState<BenchmarkConfig | null>(null);
  const [busy, setBusy] = useState<"load" | "save" | null>("load");
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);

  const load = useCallback(async () => {
    setBusy("load");
    setMessage(null);
    try {
      const next = await fetchBenchmarkConfig();
      setConfig({ ...next, max_reviews_per_place: Math.min(20000, Math.max(10, next.max_reviews_per_place || 250)) });
    } catch (error) {
      setMessage({ ok: false, text: String(error) });
    } finally {
      setBusy(null);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function save() {
    if (!config) return;
    setBusy("save");
    setMessage(null);
    try {
      const saved = await saveBenchmarkConfig({
        review_window_days: config.review_window_days,
        max_reviews_per_place: config.max_reviews_per_place,
        refresh_hours: config.refresh_hours,
        retention_days: config.retention_days,
        place_cache_enabled: config.place_cache_enabled,
      });
      setConfig({ ...saved, max_reviews_per_place: Math.min(20000, Math.max(10, saved.max_reviews_per_place || 250)) });
      setMessage({ ok: true, text: "Benchmark settings saved. The next scrape and page load use the new review window." });
    } catch (error) {
      setMessage({ ok: false, text: String(error) });
    } finally {
      setBusy(null);
    }
  }

  const options = config?.review_window_options?.length
    ? config.review_window_options
    : ([30, 60, 90, 365] as BenchmarkWindowDays[]);

  return (
    <div className="mx-auto max-w-5xl px-4 py-8">
      <h1 className="text-xl font-bold text-ink">Benchmark operations</h1>
      <p className="mt-1 max-w-3xl text-[12px] leading-relaxed text-ink/55">
        One review window decides how much history every comparison reads: both sides of the table,
        review responses, keywords and trends. Tenants see the window but cannot change it.
      </p>

      <div role="status" aria-live="polite" className="mt-4 min-h-5">
        {message ? (
          <p
            className={`rounded-[2px] px-3 py-2 text-[12px] ${
              message.ok ? "bg-emerald-100 text-emerald-800" : "bg-red-100 text-red-800"
            }`}
          >
            {message.text}
          </p>
        ) : null}
      </div>

      {busy === "load" && !config ? (
        <p className="mt-4 text-[12px] text-ink/55">Loading benchmark settings…</p>
      ) : null}

      {!config && busy === null ? (
        <button
          type="button"
          onClick={() => void load()}
          className={`mt-2 rounded-[2px] border border-deep-violet px-3 py-1.5 text-[12px] font-bold text-deep-violet ${FOCUS}`}
        >
          Retry
        </button>
      ) : null}

      {config ? (
        <>
          <section className="mt-6 rounded-[2px] border border-[var(--ui-line)] bg-white p-5">
            <h2 className="text-[13px] font-bold text-ink">Comparison window</h2>
            <p className="mt-1 max-w-2xl text-[11px] leading-relaxed text-ink/55">
              Applies to saved competitors and your own connected locations. The max reviews per
              place cap controls how many newest reviews each place contributes in the window.
            </p>

            <div className="mt-4 grid gap-4 sm:grid-cols-2">
              <label className="text-[11px] font-semibold text-ink/60">
                Review window
                <select
                  value={config.review_window_days}
                  onChange={(event) =>
                    setConfig({
                      ...config,
                      review_window_days: Number(event.target.value) as BenchmarkWindowDays,
                    })
                  }
                  className={`mt-1 min-h-10 w-full rounded-[2px] border border-[var(--ui-line)] bg-white px-2 py-1.5 text-[12px] text-ink ${FOCUS}`}
                >
                  {options.map((days) => (
                    <option key={days} value={days}>
                      {windowLabel(days)}
                    </option>
                  ))}
                </select>
                <span className="mt-1 block font-normal text-ink/45">
                  Current page label: {windowLabel(config.review_window_days)}
                </span>
              </label>

              <label className="text-[11px] font-semibold text-ink/60">
                Max reviews per place
                <input
                  type="number"
                  min={10}
                  max={20000}
                  value={Math.min(20000, Math.max(10, config.max_reviews_per_place || 250))}
                  onChange={(event) => {
                    const raw = Number(event.target.value);
                    const next = Number.isFinite(raw) ? Math.min(20000, Math.max(10, raw)) : 250;
                    setConfig({ ...config, max_reviews_per_place: next });
                  }}
                  className={`mt-1 min-h-10 w-full rounded-[2px] border border-[var(--ui-line)] px-2 py-1.5 text-[12px] text-ink ${FOCUS}`}
                />
                <span className="mt-1 block font-normal text-ink/45">
                  Upper safety limit 20,000. Admin controls the actual cap.
                </span>
              </label>
            </div>
          </section>

          <section className="mt-6 rounded-[2px] border border-[var(--ui-line)] bg-white p-5">
            <h2 className="text-[13px] font-bold text-ink">Collection</h2>
            <div className="mt-4 grid gap-4 sm:grid-cols-2">
              <label className="text-[11px] font-semibold text-ink/60">
                Refresh interval (hours)
                <input
                  type="number"
                  min={1}
                  max={168}
                  value={config.refresh_hours}
                  onChange={(event) =>
                    setConfig({ ...config, refresh_hours: Number(event.target.value) })
                  }
                  className={`mt-1 min-h-10 w-full rounded-[2px] border border-[var(--ui-line)] px-2 py-1.5 text-[12px] text-ink ${FOCUS}`}
                />
              </label>
              <label className="text-[11px] font-semibold text-ink/60">
                Snapshot retention (days)
                <input
                  type="number"
                  min={7}
                  max={3650}
                  value={config.retention_days}
                  onChange={(event) =>
                    setConfig({ ...config, retention_days: Number(event.target.value) })
                  }
                  className={`mt-1 min-h-10 w-full rounded-[2px] border border-[var(--ui-line)] px-2 py-1.5 text-[12px] text-ink ${FOCUS}`}
                />
              </label>
            </div>

            <label className="mt-4 flex max-w-2xl items-start gap-2 text-[12px] text-ink/70">
              <input
                type="checkbox"
                checked={config.place_cache_enabled}
                onChange={(event) =>
                  setConfig({ ...config, place_cache_enabled: event.target.checked })
                }
                className={`mt-0.5 ${FOCUS}`}
              />
              <span>
                Use the saved-place cache
                <span className="mt-0.5 block text-[10.5px] font-normal leading-relaxed text-ink/45">
                  On: the page serves fresh cached data and the worker fills history. Off: the page
                  may call a paid provider, but the worker still uses the same window and cap.
                </span>
              </span>
            </label>

            <p className="mt-4 text-[10.5px] leading-relaxed text-ink/45">
              Retired full-history mode is no longer applied: review reads follow the selected window
              and the configured max reviews per place.
            </p>
          </section>

          {config.capacity_warning ? (
            <p className="mt-4 rounded-[2px] border border-amber-300 bg-amber-50 px-3 py-2 text-[11px] text-amber-900">
              {config.capacity_warning}
            </p>
          ) : null}

          <div className="mt-5 flex flex-wrap items-center gap-3">
            <button
              type="button"
              onClick={() => void save()}
              disabled={busy !== null}
              className={`min-h-11 rounded-[2px] bg-deep-violet px-4 py-2 text-[12px] font-bold text-white transition active:translate-y-[1px] disabled:opacity-50 ${FOCUS}`}
            >
              {busy === "save" ? "Saving…" : "Save benchmark settings"}
            </button>
            <button
              type="button"
              onClick={() => void load()}
              disabled={busy !== null}
              className={`min-h-11 rounded-[2px] border border-[var(--ui-line)] bg-white px-4 py-2 text-[12px] font-bold text-ink/70 disabled:opacity-50 ${FOCUS}`}
            >
              Reload
            </button>
            {config.updated_at ? (
              <span className="text-[10.5px] text-ink/45">
                Last saved {new Date(config.updated_at).toLocaleString()}
              </span>
            ) : null}
          </div>
        </>
      ) : null}
    </div>
  );
}
