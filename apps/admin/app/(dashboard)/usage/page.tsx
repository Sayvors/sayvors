"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import { adminFetch } from "@/lib/admin-api";

interface TenantRow {
  tenant_id: string | null;
  email: string;
  calls: number;
  total_tokens: number;
  avg_latency_ms: number;
  last_seen: string | null;
}
interface ModelRow {
  model: string;
  api_model: string;
  calls: number;
  total_tokens: number;
}
interface UsageOverview {
  days: number;
  totals: { calls: number; total_tokens: number; active_tenants: number };
  per_tenant: TenantRow[];
  per_model: ModelRow[];
  daily: { day: string; total_tokens: number; calls: number }[];
}
interface VoiceEngineRow {
  engine: string;
  provider: string;
  api_model: string;
  notes: number;
  calls: number;
  chars: number;
  failures: number;
  avg_latency_ms: number;
}
interface VoiceAsrEngineRow {
  engine: string;
  provider: string;
  api_model: string;
  calls: number;
  duration_ms: number;
  failures: number;
  avg_latency_ms: number;
}
interface VoiceAsrUsage {
  totals: {
    calls: number;
    transcriptions: number;
    duration_ms: number;
    failed: number;
    avg_latency_ms: number;
  };
  per_engine: VoiceAsrEngineRow[];
}
interface VoiceUsageOverview {
  days: number;
  totals: { notes: number; calls: number; failed: number; chars: number; avg_latency_ms: number; active_engines: number };
  per_engine: VoiceEngineRow[];
  daily: { day: string; notes: number; chars: number }[];
  asr?: VoiceAsrUsage | null;
}
interface McpUsageCredential {
  tenant_id: string;
  email: string | null;
  kind: string;
  credential_id: string | null;
  label: string;
  prefix: string | null;
  calls: number;
  failed: number;
  last_call_at: string | null;
}
interface McpUsageOverview {
  window_days: number;
  since: string;
  summary: {
    calls: number;
    ok: number;
    denied: number;
    errors: number;
    avg_duration_ms: number;
    last_call_at: string | null;
  };
  by_tenant: {
    tenant_id: string;
    email: string | null;
    calls: number;
    ok: number;
    failed: number;
    last_call_at: string | null;
  }[];
  by_credential: McpUsageCredential[];
  by_tool: {
    tool_name: string;
    calls: number;
    failed: number;
    avg_duration_ms: number;
  }[];
}

function CompactArea({ points }: { points: { x: string; y: number }[] }) {
  const W = 520;
  const H = 96;
  const PAD = 28;
  const max = Math.max(1, ...points.map((p) => p.y));
  const n = Math.max(1, points.length - 1);
  const px = (i: number) => PAD + (i / n) * (W - PAD * 2);
  const py = (v: number) => H - 16 - (v / max) * (H - 32);
  const line = points.map((p, i) => `${i === 0 ? "M" : "L"}${px(i).toFixed(1)},${py(p.y).toFixed(1)}`).join(" ");
  const area = `${line} L${px(points.length - 1).toFixed(1)},${(H - 16).toFixed(1)} L${PAD},${(H - 16).toFixed(1)} Z`;
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="mt-2 w-full text-ink">
      {[0, 1].map((f) => {
        const t = Math.round(max * f);
        return (
          <g key={f}>
            <line x1={PAD} x2={W - PAD} y1={py(t)} y2={py(t)} stroke="currentColor" strokeOpacity={0.06} />
            <text x={PAD - 4} y={py(t) + 3} textAnchor="end" fontSize={8.5} fill="currentColor" opacity={0.4}>
              {t >= 1000 ? `${(t / 1000).toFixed(1)}K` : t}
            </text>
          </g>
        );
      })}
      <path d={area} opacity={0.1} style={{ fill: "var(--ui-ink)" }} />
      <path d={line} fill="none" strokeWidth={1.7} strokeLinejoin="round" style={{ stroke: "var(--ui-ink)" }} />
      {points.map((p, i) => (
        <circle key={i} cx={px(i)} cy={py(p.y)} r={1.4} style={{ fill: "var(--ui-ink)" }}>
          <title>{`${p.x}: ${p.y.toLocaleString()} tokens · ${points[i] ? "" : ""}`}</title>
        </circle>
      ))}
      <text x={PAD} y={H - 4} fontSize={8.5} fill="currentColor" opacity={0.35}>{points[0]?.x ?? ""}</text>
      <text x={W - PAD} y={H - 4} textAnchor="end" fontSize={8.5} fill="currentColor" opacity={0.35}>{points[points.length - 1]?.x ?? ""}</text>
    </svg>
  );
}

function prettyEngine(engine: string): { provider: string; tier: string } {
  const parts = engine.split(":");
  if (parts.length >= 3) return { provider: parts[1] || "?", tier: parts.slice(2).join(":") || "?" };
  return { provider: engine || "?", tier: "" };
}

/** Horizontal bars: one row per voice engine, scaled by notes. */
function EngineBars({ rows }: { rows: VoiceEngineRow[] }) {
  const max = Math.max(1, ...rows.map((r) => r.notes));
  return (
    <div className="mt-3 space-y-2.5">
      {rows.map((r) => {
        const { provider, tier } = prettyEngine(r.engine);
        return (
          <div key={`${r.engine}::${r.api_model}`} className="group" title={`${r.notes} notes · ${r.chars.toLocaleString()} chars · ${r.failures} failed · avg ${fmtMs(r.avg_latency_ms)}`}>
            <div className="flex items-center justify-between gap-2 text-[11px]">
              <span className="min-w-0 truncate font-semibold text-ink">
                {provider}
                {tier && <span className="ml-1.5 rounded-full bg-ink/[0.05] px-1.5 py-0.5 text-[10px] font-bold text-ink/55">{tier}</span>}
                {r.api_model && <span className="ml-1 truncate font-normal text-ink/40">{r.api_model}</span>}
              </span>
              <span className="shrink-0 tabular-nums text-ink/50">
                {r.notes} notes · {fmt(r.chars)} chars
                {r.failures > 0 && <span className="ml-1 font-bold text-red-500">{r.failures} failed</span>}
              </span>
            </div>
            <div className="mt-1 h-2.5 overflow-hidden rounded-full bg-ink/[0.06]">
              <div
                className="h-full rounded-full bg-deep-violet transition-all group-hover:bg-violet-600"
                style={{ width: `${Math.max(3, (r.notes / max) * 100)}%` }}
              />
            </div>
          </div>
        );
      })}
    </div>
  );
}

/** Vertical bars: voice notes per day. */
function VoiceDailyBars({ days }: { days: { day: string; notes: number; chars: number }[] }) {
  const W = 520;
  const H = 110;
  const PAD = 28;
  const BASE = H - 18;
  const max = Math.max(1, ...days.map((d) => d.notes));
  const n = days.length;
  const slot = (W - PAD * 2) / Math.max(1, n);
  const bw = Math.max(2, Math.min(20, slot * 0.55));
  const bh = (v: number) => Math.max(v > 0 ? 2 : 0, (v / max) * (BASE - 20));
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="mt-2 w-full text-ink" role="img" aria-label="Voice notes per day">
      <line x1={PAD} x2={W - PAD} y1={BASE} y2={BASE} stroke="currentColor" strokeOpacity={0.12} />
      <text x={PAD - 4} y={BASE - (BASE - 20) + 3} textAnchor="end" fontSize={8.5} fill="currentColor" opacity={0.4}>
        {max}
      </text>
      {days.map((d, i) => {
        const h = bh(d.notes);
        const x = PAD + slot * i + (slot - bw) / 2;
        return (
          <g key={d.day}>
            <rect x={x.toFixed(1)} y={(BASE - h).toFixed(1)} width={bw.toFixed(1)} height={h.toFixed(1)} rx={Math.min(3, bw / 2)} opacity={d.notes ? 0.85 : 0.15} style={{ fill: "var(--ui-ink)" }}>
              <title>{`${d.day}: ${d.notes} notes · ${d.chars.toLocaleString()} chars`}</title>
            </rect>
          </g>
        );
      })}
      <text x={PAD} y={H - 4} fontSize={8.5} fill="currentColor" opacity={0.35}>{days[0]?.day.slice(5) ?? ""}</text>
      <text x={W - PAD} y={H - 4} textAnchor="end" fontSize={8.5} fill="currentColor" opacity={0.35}>{days[n - 1]?.day.slice(5) ?? ""}</text>
    </svg>
  );
}

function fmt(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(2)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}K`;
  return String(n);
}
function fmtMs(ms: number): string {
  if (ms >= 1000) return `${(ms / 1000).toFixed(1)}s`;
  return `${ms}ms`;
}
function pct(part: number, whole: number): number {
  if (!whole) return 0;
  return Math.round((part / whole) * 100);
}

export default function UsagePage() {
  const [days, setDays] = useState(30);
  const [data, setData] = useState<UsageOverview | null>(null);
  const [voice, setVoice] = useState<VoiceUsageOverview | null>(null);
  const [voiceError, setVoiceError] = useState<string | null>(null);
  const [mcpUsage, setMcpUsage] = useState<McpUsageOverview | null>(null);
  const [mcpError, setMcpError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  // Stable "now" for the render so Date.now() isn't called impurely during render.
  const now = useMemo(() => Date.now(), []);

  const load = useCallback(async (d: number) => {
    const [usage, voiceData, mcpData] = await Promise.all([
      adminFetch<UsageOverview>(`/api/v1/admin/usage/overview?days=${d}`),
      // Voice slice is optional — an older API without /usage/voice
      // must not blank the token view.
      adminFetch<VoiceUsageOverview>(`/api/v1/admin/usage/voice?days=${d}`).catch((e) => {
        setVoiceError(e instanceof Error ? e.message : "Voice usage unavailable");
        return null;
      }),
      // MCP usage is optional too: older API builds lack /admin/mcp/usage.
      adminFetch<McpUsageOverview>(`/api/v1/admin/mcp/usage?days=${d}`).catch((e) => {
        setMcpError(e instanceof Error ? e.message : "MCP usage unavailable");
        return null;
      }),
    ]);
    return { usage, voiceData, mcpData };
  }, []);

  useEffect(() => {
    const cancelled = false;
    (async () => {
      try {
        const { usage, voiceData, mcpData } = await load(days);
        if (!cancelled) { setData(usage); setVoice(voiceData); setMcpUsage(mcpData); }
      } catch (e) { if (!cancelled) setError(e instanceof Error ? e.message : "Failed to load usage"); }
      finally { if (!cancelled) setLoading(false); }
    })();
  }, [days, load]);

  const tenants = useMemo(() => {
    if (!data) return [];
    const q = search.trim().toLowerCase();
    if (!q) return data.per_tenant;
    return data.per_tenant.filter((t) => t.email.toLowerCase().includes(q) || (t.tenant_id ?? "").toLowerCase().includes(q));
  }, [data, search]);

  const insights = useMemo(() => {
    if (!data || data.per_tenant.length === 0) return null;
    const total = data.totals.total_tokens || 1;
    const sorted = [...data.per_tenant].sort((a, b) => b.total_tokens - a.total_tokens);
    const top1 = sorted[0];
    const top1Share = pct(top1.total_tokens, total);
    const top3Share = pct(sorted.slice(0, 3).reduce((s, t) => s + t.total_tokens, 0), total);
    const avgPerTenant = Math.round(total / Math.max(1, data.totals.active_tenants));
    const avgPerCall = data.totals.calls ? Math.round(total / data.totals.calls) : 0;

    // dormant: last_seen > 7d ago
    const dormant = data.per_tenant.filter((t) => {
      if (!t.last_seen) return true;
      return now - new Date(t.last_seen).getTime() > 7 * 86400 * 1000;
    }).length;
    const active48h = data.per_tenant.filter((t) => t.last_seen && now - new Date(t.last_seen).getTime() < 48 * 3600 * 1000).length;

    // buckets
    const buckets = { power: 0, active: 0, light: 0 };
    for (const t of data.per_tenant) {
      if (t.total_tokens >= 10000) buckets.power++;
      else if (t.total_tokens >= 1000) buckets.active++;
      else buckets.light++;
    }

    // daily momentum
    const daily = data.daily;
    const mid = Math.floor(daily.length / 2);
    const firstHalf = daily.slice(0, mid).reduce((s, d) => s + d.total_tokens, 0);
    const secondHalf = daily.slice(mid).reduce((s, d) => s + d.total_tokens, 0);
    const growth = firstHalf ? Math.round(((secondHalf - firstHalf) / firstHalf) * 100) : 0;
    const peak = daily.reduce((m, d) => (d.total_tokens > m.total_tokens ? d : m), daily[0] ?? { day: "—", total_tokens: 0 });

    // latency
    const avgLat = Math.round(data.per_tenant.reduce((s, t) => s + t.avg_latency_ms, 0) / Math.max(1, data.per_tenant.length));
    const slow = data.per_tenant.filter((t) => t.avg_latency_ms > 3000).length;

    // model dominance
    const modelTotal = data.per_model.reduce((s, m) => s + m.total_tokens, 0) || 1;
    const leader = data.per_model[0];
    const leaderShare = leader ? pct(leader.total_tokens, modelTotal) : 0;

    return { top1, top1Share, top3Share, avgPerTenant, avgPerCall, dormant, active48h, buckets, growth, peak, avgLat, slow, leader, leaderShare };
  }, [data, now]);

  const maxTenant = Math.max(1, ...tenants.map((t) => t.total_tokens));
  const maxModel = Math.max(1, ...(data?.per_model.map((m) => m.total_tokens) ?? [1]));

  return (
    <div className="space-y-4">
      {/* compact header */}
      <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0">
          <h1 className="text-[18px] font-bold tracking-tight text-ink">Usage · people progress</h1>
          <p className="mt-1 max-w-[560px] text-[11px] leading-relaxed text-ink/50">
            Who is actually advancing — heavy users, rising adopters, and quiet tenants to nudge. Compact, actionable.
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-1.5 rounded-[2px] bg-[var(--ui-surface)] p-1 ring-1 ring-ink/[0.06]">
          {[7, 30, 90].map((d) => (
            <button
              key={d}
              onClick={() => setDays(d)}
              className={`rounded-[2px] px-3 py-1 text-[11px] font-bold transition ${days === d ? "bg-deep-violet text-white" : "text-ink/55 hover:bg-ink/[0.04] hover:text-ink"}`}
            >
              {d}d
            </button>
          ))}
        </div>
      </div>

      {loading ? (
        <div className="grid gap-2.5 sm:grid-cols-3">
          {[1, 2, 3].map((i) => (
            <div key={i} className="panel h-[76px] animate-pulse" />
          ))}
        </div>
      ) : error ? (
        <div className="panel p-8 text-center">
          <p className="text-[13px] text-ink/60">{error}</p>
          <button onClick={() => void load(days)} className="btn-primary mt-3 !py-1.5 text-[12px]">Retry</button>
        </div>
      ) : data ? (
        <>
          {/* compact KPI strip */}
          <div className="grid gap-2.5 sm:grid-cols-4">
            {[
              { label: "Total tokens", value: fmt(data.totals.total_tokens), sub: `${data.totals.calls.toLocaleString()} calls` },
              { label: "Avg / tenant", value: fmt(Math.round(data.totals.total_tokens / Math.max(1, data.totals.active_tenants))), sub: `${data.totals.active_tenants} active` },
              { label: "Avg / call", value: data.totals.calls ? fmt(Math.round(data.totals.total_tokens / data.totals.calls)) : "—", sub: `${fmt(data.totals.total_tokens)} in ${days}d` },
              { label: "Peak day", value: fmt(Math.max(0, ...data.daily.map((d) => d.total_tokens))), sub: data.daily.reduce((m, d) => (d.total_tokens > m.total_tokens ? d : m), data.daily[0] ?? { day: "—", total_tokens: 0 })?.day?.slice(5) ?? "—" },
            ].map((c) => (
              <div key={c.label} className="rounded-[2px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3.5 py-3">
                <p className="text-[10px] font-bold uppercase tracking-[0.12em] text-ink/40">{c.label}</p>
                <p className="mt-1 text-[18px] font-bold leading-none tabular-nums text-ink">{c.value}</p>
                <p className="mt-1 text-[11px] leading-none text-ink/45">{c.sub}</p>
              </div>
            ))}
          </div>

          {/* beneficial facts — compact insight row */}
          {insights && (
            <div className="grid gap-2.5 lg:grid-cols-4">
              {/* Concentration */}
              <div className="rounded-[2px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3.5 py-3">
                <p className="flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-[0.12em] text-ink/40">
                  <span className="h-1.5 w-1.5 rounded-full bg-violet-500" aria-hidden /> Concentration
                </p>
                <p className="mt-1.5 text-[12px] font-semibold leading-snug text-ink">
                  Top tenant <span className="font-bold text-deep-violet">{insights.top1Share}%</span> · Top 3 <span className="font-bold text-deep-violet">{insights.top3Share}%</span>
                </p>
                <p className="mt-1 truncate text-[11px] text-ink/50" title={insights.top1.email}>{insights.top1.email} leads with {fmt(insights.top1.total_tokens)}</p>
                <div className="mt-2 flex h-1.5 overflow-hidden rounded-full bg-ink/[0.06]">
                  <div className="bg-deep-violet" style={{ width: `${Math.min(100, insights.top1Share)}%` }} />
                  <div className="bg-violet-300" style={{ width: `${Math.max(0, insights.top3Share - insights.top1Share)}%` }} />
                </div>
                <p className="mt-1.5 text-[11px] leading-snug text-ink/45">
                  {insights.top3Share > 70 ? "Heavy reliance — grow mid-tier." : insights.top3Share < 40 ? "Healthy distribution — many progressing." : "Balanced — activate more power users."}
                </p>
              </div>

              {/* Engagement / dormancy */}
              <div className="rounded-[2px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3.5 py-3">
                <p className="flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-[0.12em] text-ink/40">
                  <span className={`h-1.5 w-1.5 rounded-full ${insights.dormant > 0 ? "bg-amber-500" : "bg-emerald-500"}`} aria-hidden /> Engagement
                </p>
                <p className="mt-1.5 text-[12px] font-semibold text-ink">
                  {insights.active48h} active 48h · <span className={insights.dormant ? "text-amber-600" : "text-emerald-600"}>{insights.dormant} dormant &gt;7d</span>
                </p>
                <div className="mt-2 flex gap-1">
                  <span className="rounded-full bg-violet-500 px-2 py-1 text-[10px] font-bold text-white">{insights.buckets.power} power</span>
                  <span className="rounded-full bg-sky-500 px-2 py-1 text-[10px] font-bold text-white">{insights.buckets.active} active</span>
                  <span className="rounded-full bg-ink/10 px-2 py-1 text-[10px] font-bold text-ink/60">{insights.buckets.light} light</span>
                </div>
                <p className="mt-1.5 text-[11px] leading-snug text-ink/45">
                  {insights.dormant > 3 ? "Nudge dormant: re-engage email + demo." : insights.buckets.power === 0 ? "No power users yet — champion 2–3 tenants." : "Retention strong — keep momentum."}
                </p>
              </div>

              {/* Momentum */}
              <div className="rounded-[2px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3.5 py-3">
                <p className="flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-[0.12em] text-ink/40">
                  <span className={`h-1.5 w-1.5 rounded-full ${insights.growth >= 0 ? "bg-emerald-500" : "bg-red-500"}`} aria-hidden /> Momentum
                </p>
                <p className="mt-1.5 flex items-baseline gap-1.5 text-[12px] font-semibold text-ink">
                  <span className={`rounded-full px-2 py-0.5 text-[11px] font-bold ${insights.growth >= 0 ? "bg-emerald-50 text-emerald-700 ring-1 ring-emerald-200" : "bg-red-50 text-red-700 ring-1 ring-red-200"}`}>
                    {insights.growth >= 0 ? "↗" : "↘"} {Math.abs(insights.growth)}%
                  </span>
                  <span>2nd half vs 1st</span>
                </p>
                <p className="mt-1 text-[11px] text-ink/50">Peak {insights.peak.day.slice(5)} · {fmt(insights.peak.total_tokens)} tokens</p>
                <p className="mt-1.5 text-[11px] leading-snug text-ink/45">
                  {insights.growth >= 10 ? "Progress accelerating — double down on top use cases." : insights.growth <= -10 ? "Usage cooling — check model outages or tenant churn." : "Steady progress — stable adoption."}
                </p>
              </div>

              {/* Efficiency */}
              <div className="rounded-[2px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3.5 py-3">
                <p className="flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-[0.12em] text-ink/40">
                  <span className={`h-1.5 w-1.5 rounded-full ${insights.slow ? "bg-amber-500" : "bg-sky-500"}`} aria-hidden /> Efficiency
                </p>
                <p className="mt-1.5 text-[12px] font-semibold text-ink">{fmt(insights.avgPerCall)} / call · {insights.leaderShare}% via {insights.leader?.model.split(":").pop() ?? "—"}</p>
                <p className="mt-1 text-[11px] text-ink/50">
                  Avg latency {fmtMs(insights.avgLat)} · {insights.slow ? `${insights.slow} slow tenants >3s` : "no slow outliers"}
                </p>
                <p className="mt-1.5 text-[11px] leading-snug text-ink/45">
                  {insights.avgPerCall > 2000 ? "Heavy prompts — explore summarization." : insights.slow ? "Latency risk — inspect provider." : "Lean usage — cost efficient."}
                </p>
              </div>
            </div>
          )}

          {/* compact two-col: daily + models */}
          <div className="grid gap-3 lg:grid-cols-5">
            <div className="panel p-3.5 lg:col-span-3">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <h2 className="text-[13px] font-bold leading-none text-ink">Daily tokens</h2>
                  <p className="mt-1 text-[11px] leading-none text-ink/45">Compact trend — {days}d, per-day totals</p>
                </div>
                <span className="rounded-full bg-ink/[0.04] px-2 py-1 text-[11px] font-semibold tabular-nums text-ink/50">{data.daily.length} days</span>
              </div>
              {data.daily.length === 0 ? (
                <p className="mt-4 rounded-[2px] bg-ink/[0.03] px-3 py-6 text-center text-[11px] text-ink/40">No daily data.</p>
              ) : (
                <CompactArea points={data.daily.map((d) => ({ x: d.day.slice(5), y: d.total_tokens }))} />
              )}
              <p className="mt-2 text-[11px] text-ink/30">{insights?.growth !== undefined && insights.growth >= 0 ? "Progress is tracked daily — watch for flat lines indicating stalled tenants." : ""}</p>
            </div>

            <div className="panel p-3.5 lg:col-span-2">
              <h2 className="text-[13px] font-bold leading-none text-ink">Top models</h2>
              <p className="mt-1 text-[11px] leading-none text-ink/45">By token share — where people get value</p>
              <div className="mt-3 space-y-2">
                {data.per_model.slice(0, 5).map((m) => (
                  <div key={m.model} className="group">
                    <div className="flex items-center justify-between gap-2 text-[11px]">
                      <span className="truncate font-semibold text-ink" title={m.model}>{m.model.split(":").pop()}</span>
                      <span className="shrink-0 tabular-nums text-ink/50">{fmt(m.total_tokens)} · {m.calls}</span>
                    </div>
                    <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-ink/[0.06]">
                      <div className="h-full rounded-full bg-deep-violet transition-all group-hover:bg-violet-600" style={{ width: `${Math.max(3, (m.total_tokens / maxModel) * 100)}%` }} />
                    </div>
                  </div>
                ))}
                {data.per_model.length === 0 && <p className="text-[11px] text-ink/40">No model data.</p>}
                {data.per_model.length > 5 && <p className="pt-1 text-[11px] text-ink/35">+{data.per_model.length - 5} more models</p>}
              </div>
              {insights?.leader && (
                <p className="mt-3 rounded-[2px] bg-violet-50 px-2.5 py-2 text-[11px] leading-snug text-violet-800 ring-1 ring-violet-100">
                  Leader <b>{insights.leader.model.split(":").pop()}</b> drives {insights.leaderShare}% of tokens — ensure it stays fast & cheap.
                </p>
              )}
            </div>
          </div>

          {/* voice models — TTS engine usage with bar charts */}
          <div className="panel p-3.5">
            <div className="flex items-start justify-between gap-2">
              <div>
                <h2 className="text-[13px] font-bold leading-none text-ink">Voice models</h2>
                <p className="mt-1 text-[11px] leading-none text-ink/45">WhatsApp voice notes — notes & characters per TTS engine</p>
              </div>
              {voice && (
                <span className="flex shrink-0 items-center gap-2">
                  <span className="rounded-full bg-ink/[0.04] px-2 py-1 text-[11px] font-semibold tabular-nums text-ink/50">
                    {voice.totals.notes.toLocaleString()} notes · {fmt(voice.totals.chars)} chars
                  </span>
                  <Link href="/voice" className="rounded-full bg-deep-violet px-2.5 py-1 text-[11px] font-bold text-white transition hover:bg-violet-600">
                    Manage engines
                  </Link>
                </span>
              )}
            </div>
            {voiceError && !voice ? (
              <p className="mt-3 rounded-[2px] bg-ink/[0.03] px-3 py-4 text-center text-[11px] text-ink/40">
                Voice usage unavailable ({voiceError}) — restart the API to pick up the voice metering endpoint.
              </p>
            ) : voice && voice.totals.calls === 0 ? (
              <p className="mt-3 rounded-[2px] bg-ink/[0.03] px-3 py-4 text-center text-[11px] text-ink/40">
                No voice notes in this period — enable voice replies per tenant to see engine usage here.
              </p>
            ) : voice ? (
              <>
                <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
                  {[
                    { label: "Voice notes", value: voice.totals.notes.toLocaleString(), sub: `${voice.totals.failed} failed` },
                    { label: "Chars spoken", value: fmt(voice.totals.chars), sub: `${voice.totals.calls.toLocaleString()} synth calls` },
                    { label: "Engines used", value: String(voice.totals.active_engines), sub: `${voice.per_engine.length} configured rows` },
                    { label: "Avg latency", value: fmtMs(voice.totals.avg_latency_ms), sub: "per synthesis" },
                  ].map((c) => (
                    <div key={c.label} className="rounded-[2px] bg-ink/[0.02] px-3 py-2 ring-1 ring-ink/[0.04]">
                      <p className="text-[10px] font-bold uppercase tracking-[0.12em] text-ink/40">{c.label}</p>
                      <p className="mt-0.5 text-[16px] font-bold leading-none tabular-nums text-ink">{c.value}</p>
                      <p className="mt-1 text-[11px] leading-none text-ink/45">{c.sub}</p>
                    </div>
                  ))}
                </div>
                <div className="mt-3 grid gap-3 lg:grid-cols-5">
                  <div className="lg:col-span-3">
                    <h3 className="text-[12px] font-bold text-ink">Notes per engine</h3>
                    <EngineBars rows={voice.per_engine} />
                  </div>
                  <div className="lg:col-span-2">
                    <h3 className="text-[12px] font-bold text-ink">Daily voice notes</h3>
                    {voice.daily.length === 0 ? (
                      <p className="mt-3 rounded-[2px] bg-ink/[0.03] px-3 py-6 text-center text-[11px] text-ink/40">No daily data.</p>
                    ) : (
                      <VoiceDailyBars days={voice.daily} />
                    )}
                  </div>
                </div>
              </>
            ) : null}
          </div>

          {/* speech-to-text: hosted/local transcription volume from voice.asr rows */}
          {voice?.asr && voice.asr.totals.calls > 0 && (
            <div className="panel p-3.5">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <h2 className="text-[13px] font-bold leading-none text-ink">Speech-to-text</h2>
                  <p className="mt-1 text-[11px] leading-none text-ink/45">
                    Inbound voice notes transcribed — audio minutes &amp; failures per ASR engine
                  </p>
                </div>
                <span className="shrink-0 rounded-full bg-ink/[0.04] px-2 py-1 text-[11px] font-semibold tabular-nums text-ink/50">
                  {(voice.asr.totals.duration_ms / 60_000).toFixed(1)} min · {voice.asr.totals.calls.toLocaleString()} calls
                </span>
              </div>
              <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
                {[
                  { label: "Transcribed", value: voice.asr.totals.transcriptions.toLocaleString(), sub: `${voice.asr.totals.calls} calls` },
                  { label: "Audio minutes", value: (voice.asr.totals.duration_ms / 60_000).toFixed(1), sub: "billed duration" },
                  { label: "Failed", value: voice.asr.totals.failed.toLocaleString(), sub: "no transcript" },
                  { label: "Avg latency", value: fmtMs(voice.asr.totals.avg_latency_ms), sub: "per transcription" },
                ].map((c) => (
                  <div key={c.label} className="rounded-[2px] bg-ink/[0.02] px-3 py-2 ring-1 ring-ink/[0.04]">
                    <p className="text-[10px] font-bold uppercase tracking-[0.12em] text-ink/40">{c.label}</p>
                    <p className="mt-0.5 text-[16px] font-bold leading-none tabular-nums text-ink">{c.value}</p>
                    <p className="mt-1 text-[11px] leading-none text-ink/45">{c.sub}</p>
                  </div>
                ))}
              </div>
              {voice.asr.per_engine.length > 0 && (
                <div className="mt-3 space-y-1.5">
                  {voice.asr.per_engine.slice(0, 6).map((engine) => (
                    <div key={`${engine.engine}:${engine.api_model}`} className="flex items-center justify-between gap-3 text-[11px]">
                      <span className="min-w-0 truncate font-semibold text-ink">
                        {engine.provider || engine.engine}
                        <span className="ml-1 font-normal text-ink/40">{engine.api_model}</span>
                      </span>
                      <span className="shrink-0 tabular-nums text-ink/50">
                        {(engine.duration_ms / 60_000).toFixed(1)} min · {engine.calls} calls
                        {engine.failures > 0 && <span className="ml-1 font-bold text-red-500">{engine.failures} failed</span>}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* MCP connections — per-credential tool usage across tenants */}
          <div className="panel p-3.5">
            <div className="flex items-start justify-between gap-2">
              <div>
                <h2 className="text-[13px] font-bold leading-none text-ink">MCP connections</h2>
                <p className="mt-1 text-[11px] leading-none text-ink/45">
                  Agent tool calls per credential and tool — volume, failures and latency
                </p>
              </div>
              {mcpUsage && (
                <span className="shrink-0 rounded-full bg-ink/[0.04] px-2 py-1 text-[11px] font-semibold tabular-nums text-ink/50">
                  {mcpUsage.summary.calls.toLocaleString()} calls · {mcpUsage.window_days}d
                </span>
              )}
            </div>
            {mcpError && !mcpUsage ? (
              <p className="mt-3 rounded-[2px] bg-ink/[0.03] px-3 py-4 text-center text-[11px] text-ink/40">
                MCP usage unavailable ({mcpError}) — restart the API to pick up the admin usage endpoint.
              </p>
            ) : mcpUsage && mcpUsage.summary.calls === 0 ? (
              <p className="mt-3 rounded-[2px] bg-ink/[0.03] px-3 py-4 text-center text-[11px] text-ink/40">
                No MCP tool calls in this period — connect a client from Settings → Connections.
              </p>
            ) : mcpUsage ? (
              <>
                <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
                  {[
                    { label: "Calls", value: mcpUsage.summary.calls.toLocaleString(), sub: `${mcpUsage.summary.ok.toLocaleString()} ok` },
                    { label: "Failed", value: (mcpUsage.summary.errors + mcpUsage.summary.denied).toLocaleString(), sub: `${mcpUsage.summary.denied} denied` },
                    { label: "Avg latency", value: fmtMs(Math.round(mcpUsage.summary.avg_duration_ms)), sub: "per tool call" },
                    { label: "Credentials used", value: String(mcpUsage.by_credential.length), sub: `${mcpUsage.by_tenant.length} tenant${mcpUsage.by_tenant.length === 1 ? "" : "s"}` },
                  ].map((c) => (
                    <div key={c.label} className="rounded-[2px] bg-ink/[0.02] px-3 py-2 ring-1 ring-ink/[0.04]">
                      <p className="text-[10px] font-bold uppercase tracking-[0.12em] text-ink/40">{c.label}</p>
                      <p className="mt-0.5 text-[16px] font-bold leading-none tabular-nums text-ink">{c.value}</p>
                      <p className="mt-1 text-[11px] leading-none text-ink/45">{c.sub}</p>
                    </div>
                  ))}
                </div>
                <div className="mt-3 grid gap-3 lg:grid-cols-5">
                  <div className="lg:col-span-3">
                    <h3 className="text-[12px] font-bold text-ink">Top credentials</h3>
                    <div className="mt-2 overflow-x-auto rounded-[2px] ring-1 ring-ink/[0.06]">
                      <table className="w-full min-w-[420px] text-[11px]">
                        <thead>
                          <tr className="bg-ink/[0.02] text-left text-[10px] uppercase tracking-wide text-ink/40">
                            <th className="px-2.5 py-2 font-bold">Connection</th>
                            <th className="px-2 py-2 font-bold">Tenant</th>
                            <th className="px-2 py-2 text-right font-bold">Calls</th>
                            <th className="px-2 py-2 text-right font-bold">Failed</th>
                            <th className="px-2.5 py-2 text-right font-bold">Last call</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-ink/[0.04] bg-[var(--ui-surface)]">
                          {mcpUsage.by_credential.slice(0, 10).map((row) => (
                            <tr key={`${row.tenant_id}:${row.kind}:${row.credential_id ?? "direct"}`} className="hover:bg-ink/[0.02]">
                              <td className="max-w-[150px] px-2.5 py-2">
                                <p className="truncate font-semibold text-ink" title={row.label}>
                                  {row.label}
                                  {row.prefix && <span className="ms-1 font-mono text-[9.5px] font-normal text-ink/35">{row.prefix}…</span>}
                                </p>
                                <p className="text-[10px] uppercase tracking-wide text-ink/35">{row.kind}</p>
                              </td>
                              <td className="max-w-[150px] truncate px-2 py-2 text-ink/60" title={row.tenant_id}>
                                {row.email ?? row.tenant_id}
                              </td>
                              <td className="px-2 py-2 text-right tabular-nums font-semibold text-ink">{row.calls.toLocaleString()}</td>
                              <td className={`px-2 py-2 text-right tabular-nums ${row.failed > 0 ? "font-bold text-amber-600" : "text-ink/50"}`}>
                                {row.failed.toLocaleString()}
                              </td>
                              <td className="whitespace-nowrap px-2.5 py-2 text-right text-ink/50">
                                {row.last_call_at ? new Date(row.last_call_at).toLocaleDateString(undefined, { month: "short", day: "numeric" }) : "—"}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                  <div className="lg:col-span-2">
                    <h3 className="text-[12px] font-bold text-ink">Top tools</h3>
                    <div className="mt-2 space-y-1.5">
                      {mcpUsage.by_tool.slice(0, 8).map((tool) => (
                        <div key={tool.tool_name} className="flex items-center justify-between gap-2 rounded-[2px] bg-ink/[0.02] px-2.5 py-1.5 text-[11px]">
                          <span className="truncate font-mono text-ink/70" title={tool.tool_name}>{tool.tool_name}</span>
                          <span className="shrink-0 tabular-nums text-ink/50">
                            {tool.calls.toLocaleString()} calls
                            {tool.failed > 0 && <span className="ms-1 font-bold text-amber-600">{tool.failed} failed</span>}
                            <span className="ms-1 text-ink/35">· {fmtMs(Math.round(tool.avg_duration_ms))}</span>
                          </span>
                        </div>
                      ))}
                      {mcpUsage.by_tool.length === 0 && (
                        <p className="rounded-[2px] bg-ink/[0.03] px-3 py-4 text-center text-[11px] text-ink/40">No tool data.</p>
                      )}
                    </div>
                  </div>
                </div>
              </>
            ) : null}
          </div>

          {/* per tenant — compact table */}
          <div className="panel p-3 sm:p-3.5">
            <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
              <h2 className="text-[13px] font-bold leading-none text-ink">Tenants by progress</h2>
              <div className="flex items-center gap-2">
                <span className="hidden text-[11px] text-ink/35 sm:inline">{tenants.length} of {data.per_tenant.length} shown</span>
                <div className="relative">
                  <svg aria-hidden width="14" height="14" viewBox="0 0 24 24" fill="none" className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-ink/30">
                    <circle cx="11" cy="11" r="6.5" stroke="currentColor" strokeWidth="1.6" />
                    <path d="M15.5 15.5L19 19" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
                  </svg>
                  <input
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                    placeholder="Filter email or id…"
                    className="w-48 rounded-[2px] border border-ink/[0.08] bg-[var(--ui-surface)] py-1.5 pl-8 pr-3 text-[11px] text-ink placeholder:text-ink/35 outline-none focus:border-[var(--ui-ink)] sm:w-56"
                  />
                </div>
              </div>
            </div>

            <div className="mt-3 overflow-x-auto rounded-[2px] ring-1 ring-ink/[0.06]">
              <table className="w-full text-[11px]">
                <thead>
                  <tr className="bg-ink/[0.02] text-left text-[10px] uppercase tracking-wide text-ink/40">
                    <th className="px-3 py-2 font-bold">Tenant</th>
                    <th className="px-2 py-2 font-bold">Tokens</th>
                    <th className="hidden px-2 py-2 font-bold sm:table-cell">Share</th>
                    <th className="px-2 py-2 text-right font-bold">Calls</th>
                    <th className="px-2 py-2 text-right font-bold">Avg</th>
                    <th className="px-3 py-2 text-right font-bold">Last active</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-ink/[0.04] bg-[var(--ui-surface)]">
                  {tenants.slice(0, 20).map((t) => {
                    const isDormant = t.last_seen ? now - new Date(t.last_seen).getTime() > 7 * 86400 * 1000 : true;
                    const isTop = insights?.top1?.tenant_id === t.tenant_id;
                    return (
                      <tr key={t.tenant_id ?? t.email} className={`transition ${isDormant ? "bg-amber-50/30 hover:bg-amber-50/50" : "hover:bg-ink/[0.02]"}`}>
                        <td className="max-w-[220px] px-3 py-2">
                          <div className="flex items-center gap-1.5">
                            <span className={`h-2 w-2 shrink-0 rounded-full ${isDormant ? "bg-amber-400" : "bg-emerald-400"}`} aria-hidden title={isDormant ? "Dormant >7d" : "Active"} />
                            <span className={`truncate font-medium ${isTop ? "font-bold text-deep-violet" : "text-ink/80"}`} title={t.tenant_id ?? ""}>{t.email}</span>
                            {isTop && <span className="rounded-full bg-deep-violet px-1.5 py-0.5 text-[9px] font-bold uppercase text-white">Top</span>}
                          </div>
                        </td>
                        <td className="px-2 py-2 font-semibold tabular-nums text-ink">{fmt(t.total_tokens)}</td>
                        <td className="hidden px-2 py-2 sm:table-cell">
                          <div className="h-1.5 w-20 overflow-hidden rounded-full bg-ink/[0.06]">
                            <div className="h-full rounded-full bg-deep-violet" style={{ width: `${Math.max(4, (t.total_tokens / maxTenant) * 100)}%` }} />
                          </div>
                        </td>
                        <td className="px-2 py-2 text-right tabular-nums text-ink/60">{t.calls}</td>
                        <td className={`px-2 py-2 text-right tabular-nums ${t.avg_latency_ms > 3000 ? "font-bold text-amber-600" : "text-ink/60"}`}>{fmtMs(t.avg_latency_ms)}</td>
                        <td className="px-3 py-2 text-right">
                          <span className={`rounded-full px-2 py-1 text-[11px] font-medium ${isDormant ? "bg-amber-50 text-amber-700 ring-1 ring-amber-200" : "text-ink/50"}`}>
                            {t.last_seen ? new Date(t.last_seen).toLocaleDateString(undefined, { month: "short", day: "numeric" }) : "—"}
                          </span>
                        </td>
                      </tr>
                    );
                  })}
                  {tenants.length === 0 && (
                    <tr>
                      <td colSpan={6} className="px-3 py-8 text-center text-ink/40">No usage in this period.</td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
            {tenants.length > 20 && <p className="mt-2 text-center text-[11px] text-ink/35">Showing top 20 by tokens · search to filter · full list {data.per_tenant.length}</p>}
            {data.per_tenant.length > 0 && (
              <div className="mt-3 grid grid-cols-3 gap-2 rounded-[2px] bg-ink/[0.02] p-2.5 text-[11px] ring-1 ring-ink/[0.04]">
                <div className="text-center">
                  <p className="font-bold tabular-nums text-ink">{insights?.buckets.power ?? 0} power</p>
                  <p className="text-ink/40">≥10K</p>
                </div>
                <div className="text-center border-x border-ink/[0.06]">
                  <p className="font-bold tabular-nums text-ink">{insights?.buckets.active ?? 0} active</p>
                  <p className="text-ink/40">1K–10K</p>
                </div>
                <div className="text-center">
                  <p className="font-bold tabular-nums text-ink">{insights?.buckets.light ?? 0} light</p>
                  <p className="text-ink/40">&lt;1K</p>
                </div>
              </div>
            )}
          </div>
        </>
      ) : null}
    </div>
  );
}
