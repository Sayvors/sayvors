"use client";

import { useEffect, useState } from "react";
import { fetchGoogleReadiness, type GoogleReadiness } from "@/lib/admin-api";

/* Aggregate Business Profile readiness. The API returns counts only — no
 * tenant ids, names, tokens, or secret values — so on-call operators can read
 * this without touching customer data. */

const FOCUS_RING =
  "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-deep-violet";

const LEVEL_STYLES = {
  critical: "border-red-200 bg-red-50 text-red-700",
  warning: "border-amber-200 bg-amber-50 text-amber-800",
  info: "border-sky-200 bg-sky-50 text-sky-800",
} as const;

const LEVEL_LABELS = {
  critical: "Critical",
  warning: "Warning",
  info: "Info",
} as const;

function errorMessage(e: unknown): string {
  return e instanceof Error ? e.message : "Could not load Google readiness.";
}

function Stat({
  label,
  value,
  hint,
}: {
  label: string;
  value: number;
  hint?: string;
}) {
  return (
    <div className="panel px-4 py-3">
      <p className="text-[10.5px] font-bold uppercase tracking-wide text-ink/45">
        {label}
      </p>
      <p className="mt-1 text-[22px] font-bold leading-none text-ink">{value}</p>
      {hint && <p className="mt-1.5 text-[10.5px] text-ink/45">{hint}</p>}
    </div>
  );
}

function Flag({
  label,
  ok,
  detail,
}: {
  label: string;
  ok: boolean;
  detail: string;
}) {
  return (
    <div className="flex items-start justify-between gap-3 rounded-[2px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3 py-2.5">
      <div className="min-w-0">
        <p className="truncate text-[11.5px] font-semibold text-ink">{label}</p>
        <p className="mt-0.5 text-[10.5px] text-ink/45">{detail}</p>
      </div>
      <span
        className={`shrink-0 rounded-full px-2 py-0.5 text-[9.5px] font-bold uppercase tracking-wide ${
          ok ? "bg-emerald-100 text-emerald-700" : "bg-red-100 text-red-700"
        }`}
      >
        {ok ? "Configured" : "Missing"}
      </span>
    </div>
  );
}

export default function GoogleReadinessPage() {
  const [data, setData] = useState<GoogleReadiness | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = () => {
    setLoading(true);
    setError(null);
    fetchGoogleReadiness()
      .then(setData)
      .catch((e) => setError(errorMessage(e)))
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    // Initial fetch runs through promise callbacks only: a synchronous
    // setState in the effect body would trigger cascading renders.
    let cancelled = false;
    fetchGoogleReadiness()
      .then((next) => {
        if (!cancelled) setData(next);
      })
      .catch((e) => {
        if (!cancelled) setError(errorMessage(e));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const alerts = data?.alerts ?? [];
  const critical = alerts.filter((a) => a.level === "critical").length;
  const warnings = alerts.filter((a) => a.level === "warning").length;
  const verificationRows = Object.entries(
    data?.verifications.by_status ?? {},
  ).sort((a, b) => b[1] - a[1]);

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-[20px] font-bold text-ink">Google readiness</h1>
          <p className="mt-0.5 text-[12px] text-ink/50">
            Aggregate Business Profile health for operators. Counts only — no
            tenant data or secret values.
          </p>
        </div>
        <div className="flex items-center gap-2">
          {data && (
            <span
              className={`rounded-full px-2.5 py-1 text-[10.5px] font-bold uppercase tracking-wide ${
                critical > 0
                  ? "bg-red-100 text-red-700"
                  : warnings > 0
                    ? "bg-amber-100 text-amber-700"
                    : "bg-emerald-100 text-emerald-700"
              }`}
            >
              {critical > 0
                ? `${critical} critical`
                : warnings > 0
                  ? `${warnings} warning${warnings === 1 ? "" : "s"}`
                  : "No blocking alerts"}
            </span>
          )}
          <button
            onClick={load}
            disabled={loading}
            className={`rounded-[2px] border border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-3 py-1.5 text-[11px] font-semibold text-ink/60 transition hover:border-deep-violet hover:text-deep-violet disabled:opacity-50 ${FOCUS_RING}`}
          >
            {loading ? "Checking…" : "Refresh"}
          </button>
        </div>
      </div>

      {error && (
        <p
          role="alert"
          className="rounded-[2px] border border-red-200 bg-red-50 px-3 py-2 text-[12px] font-medium text-red-700"
        >
          {error}
        </p>
      )}

      {loading ? (
        <div className="space-y-4" aria-hidden>
          <div className="grid gap-3 sm:grid-cols-3">
            {[0, 1, 2].map((i) => (
              <div key={i} className="panel h-16 animate-pulse" />
            ))}
          </div>
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            {[0, 1, 2, 3].map((i) => (
              <div key={i} className="panel h-24 animate-pulse" />
            ))}
          </div>
          <div className="panel h-40 animate-pulse" />
        </div>
      ) : (
        data && (
          <>
            <section aria-label="Configuration" className="space-y-2">
              <h2 className="text-[12px] font-bold text-ink">Configuration</h2>
              <div className="grid gap-2 sm:grid-cols-3">
                <Flag
                  label="Google OAuth client"
                  ok={data.config.oauth_configured}
                  detail="Client ID + secret for connect and create"
                />
                <Flag
                  label="OAuth redirect URI"
                  ok={data.config.redirect_configured}
                  detail="Callback that completes the Google connection"
                />
                <Flag
                  label="Places API key"
                  ok={data.config.places_key_configured}
                  detail="Service areas and map enrichment only; never blocks create"
                />
              </div>
            </section>

            <section aria-label="Locations" className="space-y-2">
              <h2 className="text-[12px] font-bold text-ink">Locations</h2>
              <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
                <Stat
                  label="Google locations"
                  value={data.channels.total}
                  hint={`${data.channels.active} active · ${data.channels.inactive} inactive`}
                />
                <Stat
                  label="Business accounts"
                  value={data.channels.accounts}
                  hint="Distinct portfolios across tenants"
                />
                <Stat
                  label="With OAuth token"
                  value={data.channels.with_tokens}
                  hint={`${data.channels.active_without_tokens} active missing a token`}
                />
                <Stat
                  label="Missing verification"
                  value={data.channels.missing_verification_record}
                  hint="No reminder coverage"
                />
              </div>
            </section>

            <section aria-label="Verification" className="space-y-2">
              <h2 className="text-[12px] font-bold text-ink">Verification</h2>
              <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
                <Stat label="Awaiting" value={data.verifications.awaiting} />
                <Stat label="Verified" value={data.verifications.verified} />
                <Stat label="Failed" value={data.verifications.failed} />
                <Stat
                  label="Stale > 7 days"
                  value={data.verifications.stale_pending}
                  hint="Pending too long"
                />
              </div>
              <div className="panel overflow-hidden">
                <div className="border-b border-[var(--ui-line)] px-4 py-3">
                  <p className="text-[12px] font-bold text-ink">Stored states</p>
                  <p className="text-[10.5px] text-ink/45">
                    Mirrored from Google when a merchant opens verification.
                  </p>
                </div>
                {verificationRows.length === 0 ? (
                  <p className="px-4 py-4 text-[11.5px] text-ink/50">
                    No verification records yet.
                  </p>
                ) : (
                  <ul className="divide-y divide-[var(--ui-line)]">
                    {verificationRows.map(([state, count]) => (
                      <li
                        key={state}
                        className="flex items-center justify-between gap-3 px-4 py-2.5"
                      >
                        <span className="font-mono text-[11px] text-ink/80">
                          {state}
                        </span>
                        <span className="text-[11px] font-semibold text-ink">
                          {count}
                        </span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </section>

            <section aria-label="Alerts" className="space-y-2">
              <h2 className="text-[12px] font-bold text-ink">Alerts</h2>
              {alerts.length === 0 ? (
                <p className="panel px-4 py-3 text-[11.5px] text-ink/55">
                  Nothing needs attention.
                </p>
              ) : (
                <ul className="space-y-2">
                  {alerts.map((alert) => (
                    <li
                      key={alert.key}
                      className={`flex flex-wrap items-start gap-2 rounded-[2px] border px-3 py-2 text-[11.5px] font-medium ${LEVEL_STYLES[alert.level]}`}
                    >
                      <span className="rounded-full bg-white/60 px-2 py-0.5 text-[9.5px] font-bold uppercase tracking-wide">
                        {LEVEL_LABELS[alert.level]}
                      </span>
                      <span className="min-w-0 flex-1">{alert.message}</span>
                    </li>
                  ))}
                </ul>
              )}
              <p className="text-[10.5px] text-ink/40">
                Checked{" "}
                {new Date(data.checked_at).toLocaleString(undefined, {
                  dateStyle: "medium",
                  timeStyle: "short",
                })}
              </p>
            </section>
          </>
        )
      )}
    </div>
  );
}
