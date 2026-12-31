"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { queryKeys } from "@/lib/query-keys";
import { formatMs, formatTokens, getUsageSummary } from "@/lib/api-usage";
import { useI18n } from "@/lib/i18n/I18nProvider";
import type { Dict } from "@/lib/i18n/en";

type UsageDict = Dict["usage"];

function fill(s: string, vars: Record<string, string | number>): string {
  return Object.entries(vars).reduce(
    (out, [key, value]) => out.replaceAll(`{${key}}`, String(value)),
    s,
  );
}

const DAYS_PER_PAGE = 10;

function AreaChart({ points }: { points: { x: string; y: number }[] }) {
  const { t, locale } = useI18n();
  const u = t.usage;
  const dateLocale = locale === "ar" ? "ar-SA-u-nu-latn" : "en-US";
  const fmt = (n: number) => new Intl.NumberFormat(dateLocale).format(n);
  const fmtK = (n: number) =>
    n >= 1000
      ? `${new Intl.NumberFormat(dateLocale, { minimumFractionDigits: 1, maximumFractionDigits: 1 }).format(n / 1000)}K`
      : fmt(n);
  const W = 560;
  const H = 140;
  const PAD = 28;
  const max = Math.max(1, ...points.map((p) => p.y));
  const n = Math.max(1, points.length - 1);
  const px = (i: number) => PAD + (i / n) * (W - PAD * 2);
  const py = (v: number) => H - PAD - (v / max) * (H - PAD * 2);
  const line = points.map((p, i) => `${i === 0 ? "M" : "L"}${px(i).toFixed(1)},${py(p.y).toFixed(1)}`).join(" ");
  const area = `${line} L${px(points.length - 1).toFixed(1)},${(H - PAD).toFixed(1)} L${PAD},${(H - PAD).toFixed(1)} Z`;
  const ticks = [0, 0.5, 1].map((f) => Math.round(max * f));
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="mt-3 w-full text-deep-violet dark:text-violet-soft">
      {ticks.map((t) => (
        <g key={t}>
          <line x1={PAD} x2={W - PAD} y1={py(t)} y2={py(t)} stroke="currentColor" strokeOpacity={0.08} />
          <text x={PAD - 5} y={py(t) + 3.5} textAnchor="end" fontSize={9} fill="currentColor" opacity={0.45}>
            {fmtK(t)}
          </text>
        </g>
      ))}
      <path d={area} fill="currentColor" opacity={0.12} />
      <path d={line} fill="none" stroke="currentColor" strokeWidth={2} strokeLinejoin="round" />
      {points.map((p, i) => (
        <circle key={i} cx={px(i)} cy={py(p.y)} r={i === points.length - 1 ? 3 : 1.6} fill="currentColor">
          <title>{fill(u.tooltipLine, { x: p.x, y: formatTokens(p.y, dateLocale) })}</title>
        </circle>
      ))}
      <text x={PAD} y={H - 8} fontSize={9} fill="currentColor" opacity={0.45}>
        {points[0]?.x ?? ""}
      </text>
      <text x={W - PAD} y={H - 8} textAnchor="end" fontSize={9} fill="currentColor" opacity={0.45}>
        {points[points.length - 1]?.x ?? ""}
      </text>
    </svg>
  );
}

function dayLabel(iso: string, dateLocale: string): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso);
  if (!m) return iso.slice(5);
  // Construct in local time to avoid UTC-midnight shifting the day in +03.
  return new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3])).toLocaleDateString(dateLocale, {
    month: "short",
    day: "numeric",
  });
}
function SplitDonut({ a, b, labelA, labelB }: { a: number; b: number; labelA: string; labelB: string }) {
  const { t, locale } = useI18n();
  const u = t.usage;
  const dateLocale = locale === "ar" ? "ar-SA-u-nu-latn" : "en-US";
  const fmt = (n: number) => new Intl.NumberFormat(dateLocale).format(n);
  const total = Math.max(1, a + b);
  const R = 44;
  const C = 2 * Math.PI * R;
  const fracA = a / total;
  return (
    <div className="flex items-center gap-4 text-deep-violet dark:text-violet-soft">
      <svg width={110} height={110} viewBox="0 0 110 110">
        <circle cx={55} cy={55} r={R} fill="none" strokeWidth={14} stroke="currentColor" strokeOpacity={0.12} />
        <circle
          cx={55} cy={55} r={R} fill="none" stroke="currentColor" strokeWidth={14}
          strokeDasharray={`${(fracA * C).toFixed(1)} ${C.toFixed(1)}`}
          transform="rotate(-90 55 55)" strokeLinecap="round"
        />
        <text x={55} y={52} textAnchor="middle" fontSize={14} fontWeight={800} fill="currentColor">
          {total >= 1000 ? `${new Intl.NumberFormat(dateLocale, { minimumFractionDigits: 1, maximumFractionDigits: 1 }).format(total / 1000)}K` : fmt(total)}
        </text>
        <text x={55} y={66} textAnchor="middle" fontSize={9} fill="currentColor" opacity={0.5}>
          {u.tokensWord}
        </text>
      </svg>
      <div className="space-y-1.5 text-[12px]">
        {[
          { label: labelA, value: a, color: "bg-deep-violet dark:bg-violet-soft" },
          { label: labelB, value: b, color: "bg-magenta" },
        ].map((r) => (
          <div key={r.label} className="flex items-center gap-2">
            <span className={`h-2.5 w-2.5 rounded-full ${r.color}`} />
            <span className="text-ink/60 dark:text-fog/60">{r.label}</span>
            <span className="font-bold tabular-nums text-ink dark:text-fog">{fmt(Math.round((r.value / total) * 100))}%</span>
          </div>
        ))}
      </div>
    </div>
  );
}

export default function UsagePage() {
  const [days, setDays] = useState(30);
  const [page, setPage] = useState(1);
  const { t, locale } = useI18n();
  const u: UsageDict = t.usage;
  const dateLocale = locale === "ar" ? "ar-SA-u-nu-latn" : "en-US";
  const fmt = (n: number) => new Intl.NumberFormat(dateLocale).format(n);
  const DAY_OPTIONS = [
    { days: 1, label: fill(u.daysN, { n: fmt(1) }) },
    { days: 7, label: fill(u.daysN, { n: fmt(7) }) },
    { days: 30, label: fill(u.daysN, { n: fmt(30) }) },
    { days: 90, label: fill(u.daysN, { n: fmt(90) }) },
    { days: 365, label: u.yearOne },
  ];

  const summaryQuery = useQuery({
    queryKey: queryKeys.usage.summary(days),
    queryFn: () => getUsageSummary(days),
    staleTime: 30 * 1000,
    // Keep the current period's cards mounted while the next period loads.
    // Swapping the whole page to a skeleton on every period change caused a
    // full relayout (and an occasional doubled frame on iPad Safari).
    placeholderData: (previous) => previous,
  });
  const data = summaryQuery.data ?? null;
  const loading = summaryQuery.isPending && data === null;
  const error = summaryQuery.isError
    ? summaryQuery.error instanceof Error
      ? summaryQuery.error.message
      : u.loadFail
    : null;

  const engineering = data?.engineering ?? null;
  const byPurpose = engineering?.by_purpose ?? [];
  const maxPurpose = Math.max(1, ...byPurpose.map((p) => p.total_tokens));
  // Defensive defaults: older backends may omit keys.
  const totals = data?.totals ?? { calls: 0, prompt_tokens: 0, completion_tokens: 0, total_tokens: 0, avg_latency_ms: 0 };
  const daily = data?.daily ?? [];
  const dailyDesc = [...daily].reverse();
  const pageCount = Math.max(1, Math.ceil(dailyDesc.length / DAYS_PER_PAGE));
  const safePage = Math.min(page, pageCount);
  const pageRows = dailyDesc.slice(
    (safePage - 1) * DAYS_PER_PAGE,
    safePage * DAYS_PER_PAGE,
  );

  return (
    <div className="h-full overflow-y-auto bg-fog dark:bg-ink">
      <div className="space-y-5 p-4 sm:p-6">
        <div className="flex flex-col items-start justify-between gap-3 sm:flex-row sm:items-center">
          <div>
            <h1 className="text-[20px] font-bold text-ink dark:text-fog sm:text-[22px]">{engineering ? u.title : u.ownerTitle}</h1>
            <p className="mt-0.5 text-[12px] text-ink/65 dark:text-fog/65 sm:text-[13px]">
              {engineering ? u.sub : u.ownerSub}
            </p>
          </div>
          <div className="flex gap-1.5">
            {DAY_OPTIONS.map((o) => (
              <button
                key={o.days}
                type="button"
                onClick={() => {
                  setDays(o.days);
                  setPage(1);
                }}
                className={[
                  "rounded-lg px-3 py-1.5 text-[12px] font-semibold transition",
                  days === o.days ? "bg-deep-violet text-white" : "bg-white dark:bg-[#1d1636] text-ink/60 dark:text-fog/60 hover:bg-ink/[0.04] dark:hover:bg-fog/[0.04]",
                ].join(" ")}
              >
                {o.label}
              </button>
            ))}
          </div>
        </div>

        {loading ? (
          <div className="grid gap-3 sm:grid-cols-3">
            {Array.from({ length: 3 }).map((_, i) => (
              <div key={i} className="h-[93px] rounded-[8px] border-2 border-white bg-white/60 dark:border-fog/[0.06] dark:bg-fog/[0.04]" />
            ))}
          </div>
        ) : error ? (
          <div className="rounded-[8px] border-2 border-white bg-white dark:border-fog/[0.06] dark:bg-[#1d1636] p-10 text-center">
            <p className="text-[13px] font-medium text-ink/60 dark:text-fog/60">{error}</p>
            <button
              type="button"
              onClick={() => void summaryQuery.refetch()}
              className="mt-3 rounded-[8px] bg-deep-violet px-5 py-2 text-[12px] font-bold text-white"
            >
              {u.retry}
            </button>
          </div>
        ) : data ? (
          <>
            {/* Owner view: plain words, counters that agree with Billing */}
            <div className="grid gap-3 sm:grid-cols-3">
              {[
                { label: u.repliesDrafted, value: fmt(data.owner.replies_drafted) },
                { label: u.reviewsAnalysed, value: fmt(data.owner.reviews_analysed) },
                { label: u.creditUsed, value: `$${(data.owner.credit_used_cents / 100).toFixed(2)}` },
              ].map((c) => (
                <div key={c.label} className="rounded-[8px] border-2 border-white bg-white dark:border-fog/[0.06] dark:bg-[#1d1636] p-4">
                  <div className="text-[10px] font-bold uppercase tracking-[0.12em] text-ink/65 dark:text-fog/65">{c.label}</div>
                  <div className="mt-2 font-display text-[22px] font-bold tabular-nums text-ink dark:text-fog">{c.value}</div>
                </div>
              ))}
            </div>

            {daily.length === 0 ? (
              <p className="text-[12px] text-ink/65 dark:text-fog/65">{u.noData}</p>
            ) : (
              <div className="rounded-[8px] border-2 border-white bg-white dark:border-fog/[0.06] dark:bg-[#1d1636] p-4 text-ink dark:text-fog">
                <h2 className="text-[16px] font-bold text-ink dark:text-fog">{u.ownerDailyTitle}</h2>
                <p className="text-[12px] text-ink/65 dark:text-fog/65">{u.ownerDailySub}</p>
                <AreaChart points={daily.map((d) => ({ x: dayLabel(d.day, dateLocale), y: d.calls }))} />
              </div>
            )}

            {/* Engineering view — server-gated to Sayvors platform staff only */}
            {engineering && (
              <div className="space-y-5 border-t border-ink/[0.08] pt-5 dark:border-fog/[0.08]">
                <h2 className="text-[16px] font-bold text-ink dark:text-fog">{u.engineeringTitle}</h2>
                <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
                  {[
                    { label: u.statTotal, value: formatTokens(totals.total_tokens, dateLocale) },
                    { label: u.statCalls, value: fmt(totals.calls) },
                    { label: u.statSplit, value: `${formatTokens(totals.prompt_tokens, dateLocale)} / ${formatTokens(totals.completion_tokens, dateLocale)}` },
                    { label: u.statLatency, value: formatMs(totals.avg_latency_ms, dateLocale) },
                  ].map((c) => (
                    <div key={c.label} className="rounded-[8px] border-2 border-white bg-white dark:border-fog/[0.06] dark:bg-[#1d1636] p-4">
                      <div className="text-[10px] font-bold uppercase tracking-[0.12em] text-ink/65 dark:text-fog/65">{c.label}</div>
                      <div className="mt-2 font-display text-[22px] font-bold tabular-nums text-ink dark:text-fog">{c.value}</div>
                    </div>
                  ))}
                </div>

                <div className="grid gap-3 lg:grid-cols-2">
                  <div className="rounded-[8px] border-2 border-white bg-white dark:border-fog/[0.06] dark:bg-[#1d1636] p-4 text-ink dark:text-fog">
                    <h2 className="text-[16px] font-bold text-ink dark:text-fog">{u.trendTitle}</h2>
                    <p className="text-[12px] text-ink/65 dark:text-fog/65">{u.trendSub}</p>
                    {daily.length === 0 ? (
                      <p className="mt-3 text-[12px] text-ink/65 dark:text-fog/65">{u.noData}</p>
                    ) : (
                      <AreaChart points={daily.map((d) => ({ x: dayLabel(d.day, dateLocale), y: d.total_tokens }))} />
                    )}
                  </div>
                  <div className="rounded-[8px] border-2 border-white bg-white dark:border-fog/[0.06] dark:bg-[#1d1636] p-4 text-ink dark:text-fog">
                    <h2 className="text-[16px] font-bold text-ink dark:text-fog">{u.splitTitle}</h2>
                    <p className="text-[12px] text-ink/65 dark:text-fog/65">{u.splitSub}</p>
                    <div className="mt-3">
                      <SplitDonut
                        a={totals.prompt_tokens}
                        b={totals.completion_tokens}
                        labelA={u.promptL}
                        labelB={u.completionL}
                      />
                    </div>
                  </div>
                </div>

                <div className="rounded-[8px] border-2 border-white bg-white dark:border-fog/[0.06] dark:bg-[#1d1636] p-4">
                  <h2 className="text-[16px] font-bold text-ink dark:text-fog">{u.featTitle}</h2>
                  <p className="text-[12px] text-ink/65 dark:text-fog/65">{u.featSub}</p>
                  {byPurpose.length === 0 ? (
                    <p className="mt-3 text-[12px] text-ink/65 dark:text-fog/65">{u.noData}</p>
                  ) : (
                    <div className="mt-3 space-y-2">
                      {byPurpose.map((p, i) => (
                        <div key={p.purpose} className="flex items-center gap-2 text-[12px]">
                          <span className="w-40 truncate font-medium text-ink/70 dark:text-fog/70">{p.purpose}</span>
                          <div className="h-2 flex-1 overflow-hidden rounded-full bg-ink/[0.06] dark:bg-fog/[0.06]">
                            <div
                              className={["h-full rounded-full", i % 3 === 0 ? "bg-deep-violet dark:bg-violet-soft" : i % 3 === 1 ? "bg-magenta" : "bg-sky-500"].join(" ")}
                              style={{ width: `${Math.max(2, (p.total_tokens / maxPurpose) * 100)}%` }}
                            />
                          </div>
                          <span className="w-16 text-right tabular-nums text-ink/65 dark:text-fog/65">{formatTokens(p.total_tokens, dateLocale)}</span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                <div className="rounded-[8px] border-2 border-white bg-white dark:border-fog/[0.06] dark:bg-[#1d1636] p-4">
                  <h2 className="text-[16px] font-bold text-ink dark:text-fog">{u.dayTitle}</h2>
                  <p className="text-[12px] text-ink/65 dark:text-fog/65">{u.daySub}</p>
                  {daily.length === 0 ? (
                    <p className="mt-3 text-[12px] text-ink/65 dark:text-fog/65">{u.noData}</p>
                  ) : (
                    <>
                      <div className="mt-3 hidden overflow-x-auto sm:block">
                        <table className="w-full text-left text-[12px]">
                          <thead>
                            <tr className="border-b border-ink/[0.08] dark:border-fog/[0.08] text-[10px] uppercase tracking-[0.12em] text-ink/65 dark:text-fog/65">
                              <th className="py-2 pr-3 font-bold">{u.thDay}</th>
                              <th className="py-2 pr-3 text-right font-bold">{u.thCalls}</th>
                              <th className="py-2 pr-3 text-right font-bold">{u.thPrompt}</th>
                              <th className="py-2 pr-3 text-right font-bold">{u.thCompletion}</th>
                              <th className="py-2 pr-3 text-right font-bold">{u.thLatency}</th>
                              <th className="py-2 text-right font-bold">{u.thTotal}</th>
                            </tr>
                          </thead>
                          <tbody>
                            {pageRows.map((d) => (
                              <tr key={d.day} className="border-b border-ink/[0.04] dark:border-fog/[0.04] last:border-0">
                                <td className="py-2 pr-3 font-semibold text-ink dark:text-fog">{dayLabel(d.day, dateLocale)}</td>
                                <td className="py-2 pr-3 text-right tabular-nums text-ink/65 dark:text-fog/65">{fmt(d.calls)}</td>
                                <td className="py-2 pr-3 text-right tabular-nums text-ink/65 dark:text-fog/65">{formatTokens(d.prompt_tokens ?? 0, dateLocale)}</td>
                                <td className="py-2 pr-3 text-right tabular-nums text-ink/65 dark:text-fog/65">{formatTokens(d.completion_tokens ?? 0, dateLocale)}</td>
                                <td className="py-2 pr-3 text-right tabular-nums text-ink/65 dark:text-fog/65">{formatMs(d.avg_latency_ms ?? 0, dateLocale)}</td>
                                <td className="py-2 text-right font-bold tabular-nums text-ink dark:text-fog">{formatTokens(d.total_tokens, dateLocale)}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                      <div className="mt-3 flex flex-wrap items-center justify-between gap-3 border-t border-ink/[0.06] pt-3 dark:border-fog/[0.08]">
                        <p className="text-[11px] tabular-nums text-ink/65 dark:text-fog/65">
                          {fill(u.showingLine, { from: fmt((safePage - 1) * DAYS_PER_PAGE + 1), to: fmt(Math.min(safePage * DAYS_PER_PAGE, dailyDesc.length)), total: fmt(dailyDesc.length) })}
                        </p>
                        <div className="flex items-center gap-2">
                          <button
                            type="button"
                            onClick={() => setPage(Math.max(1, safePage - 1))}
                            disabled={safePage <= 1}
                            className="rounded-lg border border-ink/[0.08] bg-white px-3 py-1.5 text-[11px] font-semibold text-ink transition hover:border-deep-violet/30 disabled:cursor-not-allowed disabled:opacity-40 dark:border-fog/[0.1] dark:bg-[#1d1636] dark:text-fog"
                          >
                            {u.prev}
                          </button>
                          <span className="text-[11px] font-semibold tabular-nums text-ink/65 dark:text-fog/65">
                            {fill(u.pageLine, { p: fmt(safePage), n: fmt(pageCount) })}
                          </span>
                          <button
                            type="button"
                            onClick={() => setPage(Math.min(pageCount, safePage + 1))}
                            disabled={safePage >= pageCount}
                            className="rounded-lg border border-ink/[0.08] bg-white px-3 py-1.5 text-[11px] font-semibold text-ink transition hover:border-deep-violet/30 disabled:cursor-not-allowed disabled:opacity-40 dark:border-fog/[0.1] dark:bg-[#1d1636] dark:text-fog"
                          >
                            {u.next}
                          </button>
                        </div>
                      </div>
                    </>
                  )}
                </div>
              </div>
            )}
          </>
        ) : null}
      </div>
    </div>
  );
}
