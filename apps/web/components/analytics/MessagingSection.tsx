"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import PlatformMark, { platformLabel } from "@/components/channels/PlatformMark";
import { FactSource } from "@/components/analytics/FactSource";
import {
  fetchMessagingOverview,
  type MessagingOverview,
} from "@/lib/api-analytics";
import { useI18n } from "@/lib/i18n/I18nProvider";
import { RIYADH_TIME_ZONE, toRiyadhHours } from "./riyadh-hours";

/*
 * Messages & response speed across WhatsApp / Instagram / Facebook.
 *
 * Reads the backend's stored daily rollups (`channel_daily_metrics`) — the
 * worker computes, this section just renders. It owns its fetch and fails
 * quiet: any error renders nothing, so a rollup hiccup can never take down
 * the Overview page around it.
 *
 * Theme: the Team page's flat system, which needs its `.team-ui` ancestor —
 * that class DEFINES the --ui-* variables (and the #F5F5F5 page); without it
 * every var() below silently resolves to nothing. Three colours only: ink,
 * surface, sunken — direction/status is carried by weight and inversion,
 * never by hue (the StatusBadge rule from the team page).
 */

const INK = "text-[var(--ui-text)]";
const INK2 = "text-[var(--ui-ink-2)]";

function fill(s: string, vars: Record<string, string | number>): string {
  return Object.entries(vars).reduce(
    (out, [key, value]) => out.replaceAll(`{${key}}`, String(value)),
    s,
  );
}

function Delta({ value }: { value: number | null }) {
  if (value === null) return null;
  const up = value > 0;
  const down = value < 0;
  // No hue: "worse" inverts to ink, "better" sits on sunken, "flat" dims.
  return (
    <span
      className={`inline-flex shrink-0 items-center rounded-[8px] px-2 py-0.5 text-[11px] font-bold tabular-nums ${
        down
          ? "bg-[var(--ui-ink)] text-[var(--ui-on-ink)]"
          : up
            ? "bg-[var(--ui-sunken)] text-[var(--ui-text)]"
            : "bg-[var(--ui-sunken)] text-[var(--ui-ink-2)]"
      }`}
    >
      {up ? "+" : ""}{value}%
    </span>
  );
}

/** Inbound delta is "more" (busy) — neutral colour; reply volume up = good. */
function countDelta(cur: number, prev: number): number | null {
  if (prev === 0) return null;
  return Math.round((cur - prev) / prev * 100);
}

/** One active rollup row is enough to show the section, even at zero traffic. */
function hasMessagingData(d: MessagingOverview | null): boolean {
  return !!d && (d.channels.length > 0 || d.totals.messages_in > 0 || d.totals.messages_out > 0);
}

export default function MessagingSection({
  days,
  refreshToken,
  onHasData,
}: {
  days: number;
  refreshToken: number;
  /** Tells the page whether messaging has anything to show, so a
   *  WhatsApp-only tenant skips the "No review data yet" empty state. */
  onHasData?: (has: boolean) => void;
}) {
  const { t: tr, locale } = useI18n();
  const copy = tr.analytics.messaging;
  const timeLocale = locale === "ar" ? "ar-SA-u-nu-latn" : "en-US";
  const [data, setData] = useState<MessagingOverview | null>(null);
  const hasLoaded = useRef(false);

  useEffect(() => {
    let cancelled = false;
    fetchMessagingOverview(days)
      .then((d) => {
        if (!cancelled) {
          setData(d);
          hasLoaded.current = true;
          onHasData?.(hasMessagingData(d));
        }
      })
      .catch(() => {
        // Fail quiet: the section vanishes rather than erroring the page.
        if (!cancelled && !hasLoaded.current) {
          setData(null);
          onHasData?.(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [days, refreshToken, onHasData]);

  // No rows yet (worker hasn't run / brand-new tenant) — show nothing.
  if (!data || !hasMessagingData(data)) {
    return null;
  }

  const t = data.totals;
  const byHour = data.by_hour_in ? toRiyadhHours(data.by_hour_in) : null;
  const hasHourly = !!byHour && byHour.some((v) => v > 0);

  return (
    /* .team-ui scopes the --ui-* variables and paints the #F5F5F5 page, so
       this reads as the Team page's world embedded in the Overview tab. */
    <section aria-label={copy.title} className="team-ui rounded-[8px] p-4 sm:p-6">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className={`text-[15px] font-bold ${INK}`}>{copy.title}</h2>
        {t.as_of && (
          <p className={`text-[11.5px] ${INK2}`}>
            {fill(copy.updated, {
              time: new Date(t.as_of).toLocaleTimeString(timeLocale, {
                hour: "numeric",
                minute: "2-digit",
                timeZone: RIYADH_TIME_ZONE,
              }),
              days,
            })}
          </p>
        )}
      </div>

      <div className="mt-5 grid gap-5 sm:gap-6 lg:grid-cols-2">
        {/* Scorecard — volume per channel, previous period beside it */}
        <div className={`ui-card p-5 ${hasHourly ? "" : "lg:col-span-2"}`}>
          <h3 className={`text-[13px] font-bold ${INK}`}>{copy.byChannel}</h3>
          <ul className="mt-4 divide-y divide-[var(--ui-line)]">
            {data.channels.map((c) => {
              const slug = c.platform === "google_reviews" ? "google-business" : c.platform;
              return (
                <li key={c.channel_id} className="flex items-center gap-3 py-3 first:pt-1 last:pb-1">
                  {/* The link IS the left slot, so the row keeps its shape */}
                  <Link
                    href={`/dashboard/channels/${slug}`}
                    className="group flex min-w-0 flex-1 items-center gap-3 focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-[var(--ui-ink)]"
                  >
                    <PlatformMark platform={c.platform} size={16} />
                    <div className="min-w-0">
                      <p className={`truncate text-[12.5px] font-semibold group-hover:underline group-hover:underline-offset-2 ${INK}`}>
                        {platformLabel(c.platform)}
                      </p>
                      <p className={`mt-0.5 text-[11px] tabular-nums ${INK2}`}>
                        {fill(copy.conversations, { n: c.conversations })}
                        {c.comments_in > 0 ? ` · ${fill(copy.comments, { n: c.comments_in })}` : ""}
                      </p>
                    </div>
                  </Link>
                  <div className="shrink-0 text-end">
                    <p className={`text-[13px] font-bold tabular-nums ${INK}`}>
                      {c.messages_in} <span className={`text-[10.5px] font-medium ${INK2}`}>{copy.inbound}</span>
                    </p>
                    <div className="mt-1 flex justify-end">
                      <Delta value={countDelta(c.messages_in, c.messages_in_prev)} />
                    </div>
                  </div>
                </li>
              );
            })}
          </ul>
        </div>

        {/* Best-time heatmap — inbound volume by Riyadh hour of day */}
        {byHour && hasHourly && (
          <div className="ui-card p-5">
            <h3 className={`text-[13px] font-bold ${INK}`}>{copy.bestTimeToReply}</h3>
            <p className={`mt-1 text-[11.5px] ${INK2}`}>
              {fill(copy.bestTimeHint, { days })}
            </p>
            <div className="mt-4 flex items-end gap-1" style={{ height: 64 }}>
              {byHour.map((count, hour) => {
                const max = Math.max(...byHour, 1);
                const pct = (count / max) * 100;
                return (
                  <div
                    key={hour}
                    className="flex flex-1 flex-col items-center justify-end"
                    title={fill(copy.messagesTooltip, { hour, count })}
                  >
                    <div
                      className="w-full rounded-t-[8px] bg-[#3D1D6E] transition-all"
                      style={{ height: `${Math.max(2, pct)}%`, opacity: count > 0 ? 1 : 0.15 }}
                    />
                  </div>
                );
              })}
            </div>
            <div className="mt-1 flex justify-between text-[9px] tabular-nums text-[var(--ui-ink-2)]" dir="ltr">
              <span>0h</span>
              <span>6h</span>
              <span>12h</span>
              <span>18h</span>
              <span>23h</span>
            </div>
          </div>
        )}
        {/* AI vs human — deflection framing. Reads stored ai_handled_out
            from the daily rollup; no request-time computation. */}
        <div className="ui-card p-5 lg:col-span-2">
        {(() => {
          const ai = Math.max(0, t.ai_handled_out ?? 0);
          const human = Math.max(0, t.human_handled_out ?? 0);
          const out = Math.max(0, t.messages_out ?? 0);
          const legacy = Math.max(0, out - ai - human);
          const total = Math.max(1, ai + human + legacy);
          const pct = (n: number) => Math.round((n / total) * 100);
          const aiPct = out > 0 ? Math.round((ai / out) * 100) : 0;
          return (
            <>
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <h3 className={`text-[13px] font-bold ${INK}`}>{copy.aiVsHuman}</h3>
                <p className={`text-[11px] tabular-nums ${INK2}`}>{fill(copy.outbound, { n: out })}</p>
              </div>
              <div
                className="mt-4 flex h-3 w-full overflow-hidden rounded-full bg-[var(--ui-sunken)]"
                role="img"
                aria-label={`${copy.aiHandled} ${ai}, ${copy.humanHandled} ${human}${legacy > 0 ? `, ${copy.legacy} ${legacy}` : ""}`}
              >
                {ai > 0 && <div className="h-full bg-[#3D1D6E]" style={{ width: `${pct(ai)}%` }} title={`${copy.aiHandled} ${ai}`} />}
                {human > 0 && <div className="h-full bg-[#B0338A]" style={{ width: `${pct(human)}%` }} title={`${copy.humanHandled} ${human}`} />}
                {legacy > 0 && <div className="h-full bg-[#FF4F6E]" style={{ width: `${pct(legacy)}%` }} title={`${copy.legacy} ${legacy}`} />}
              </div>
              <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-[11px]">
                <span className={`inline-flex items-center gap-1.5 ${INK2}`}>
                  <span className="h-2 w-2 rounded-full bg-[#3D1D6E]" aria-hidden />
                  <span className={`font-semibold ${INK}`}>{ai}</span> {copy.aiHandled}
                </span>
                <span className={`inline-flex items-center gap-1.5 ${INK2}`}>
                  <span className="h-2 w-2 rounded-full bg-[#B0338A]" aria-hidden />
                  <span className={`font-semibold ${INK}`}>{human}</span> {copy.humanHandled}
                </span>
                {legacy > 0 && (
                  <span className={`inline-flex items-center gap-1.5 ${INK2}`}>
                    <span className="h-2 w-2 rounded-full bg-[#FF4F6E]" aria-hidden />
                    <span className={`font-semibold ${INK}`}>{legacy}</span> {copy.legacy}
                  </span>
                )}
              </div>
              {out > 0 && (
                <p className={`mt-3 border-t border-[var(--ui-line)] pt-3 text-[11.5px] font-medium leading-relaxed ${INK2}`}>
                  {fill(copy.aiHandledPct, { pct: aiPct })}
                  {t.ai_handled_out_prev !== null && (t.ai_handled_out_prev ?? 0) > 0
                    ? fill(copy.wasLastPeriod, {
                        pct: Math.round(((t.ai_handled_out_prev ?? 0) / Math.max(1, t.messages_out_prev)) * 100),
                      })
                    : ""}
                </p>
              )}
            </>
          );
        })()}
        </div>
      </div>
      <FactSource
        source={copy.source}
        detail={
          t.as_of
            ? fill(copy.updated, {
                time: new Date(t.as_of).toLocaleTimeString(timeLocale, {
                  hour: "numeric",
                  minute: "2-digit",
                  timeZone: RIYADH_TIME_ZONE,
                }),
                days,
              })
            : fill(copy.window, { days })
        }
      />
    </section>
  );
}
