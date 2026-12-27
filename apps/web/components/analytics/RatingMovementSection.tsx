"use client";

import Link from "next/link";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";

import {
  fetchGuardDailyChanges,
  fetchRatingMovement,
  type RatingMovementMonth,
} from "@/lib/api-analytics";
import { useI18n } from "@/lib/i18n/I18nProvider";
import { queryKeys } from "@/lib/query-keys";
import PlanRequiredCard from "@/components/billing/PlanRequiredCard";
import { isEntitlementError } from "@/lib/entitlements";

const MONTH_FILTERS = [3, 6, 12] as const;
const GUARD_FILTERS = [7, 30, 90] as const;

function monthLabel(month: string, locale: string): string {
  const date = new Date(`${month}-01T00:00:00Z`);
  if (Number.isNaN(date.getTime())) return month;
  return new Intl.DateTimeFormat(locale === "ar" ? "ar-SA-u-nu-latn" : "en-US", {
    month: "short",
  }).format(date);
}

function fullMonthLabel(month: string, locale: string): string {
  const date = new Date(`${month}-01T00:00:00Z`);
  if (Number.isNaN(date.getTime())) return month;
  return new Intl.DateTimeFormat(locale === "ar" ? "ar-SA-u-nu-latn" : "en-US", {
    month: "short",
    year: "numeric",
  }).format(date);
}

function dayLabel(date: string, locale: string): string {
  const parsed = new Date(`${date}T00:00:00Z`);
  if (Number.isNaN(parsed.getTime())) return date;
  return new Intl.DateTimeFormat(locale === "ar" ? "ar-SA-u-nu-latn" : "en-US", {
    month: "short",
    day: "numeric",
  }).format(parsed);
}

function RatingMovementChart({
  items,
  locale,
  ariaLabel,
  noPriorLabel,
  reviewsLabel,
}: {
  items: RatingMovementMonth[];
  locale: string;
  ariaLabel: string;
  noPriorLabel: string;
  reviewsLabel: (n: number) => string;
}) {
  const width = Math.max(360, items.length * 66);
  const height = 214;
  const zeroY = 112;
  const maxBar = 70;
  const slot = width / Math.max(1, items.length);
  const barW = Math.min(30, slot * 0.46);
  const maxAbs = Math.max(0.1, ...items.map((i) => Math.abs(i.delta ?? 0)));

  return (
    <div className="overflow-x-auto">
      <svg
        viewBox={`0 0 ${width} ${height}`}
        style={{ minWidth: width }}
        className="h-56 w-full"
        role="img"
        aria-label={ariaLabel}
      >
        <line
          x1="12"
          x2={width - 12}
          y1={zeroY}
          y2={zeroY}
          stroke="var(--ui-line-strong)"
          strokeWidth="1"
        />
        {items.map((item, index) => {
          const cx = slot * (index + 0.5);
          const delta = item.delta;
          const hasDelta = delta !== null;
          const barH = hasDelta
            ? Math.max(3, (Math.abs(delta) / maxAbs) * maxBar)
            : 0;
          const y =
            hasDelta && delta > 0
              ? zeroY - barH
              : hasDelta && delta === 0
                ? zeroY - 1.5
                : zeroY;
          const color =
            delta === null
              ? "#9CA3AF"
              : delta > 0
                ? "#0B6B47"
                : delta < 0
                  ? "#B42318"
                  : "#6B7280";
          const valueText =
            delta === null ? "–" : `${delta > 0 ? "+" : ""}${delta.toFixed(2)}`;
          const valueY =
            delta !== null && delta < 0
              ? zeroY + barH + 12
              : delta !== null && delta > 0
                ? zeroY - barH - 5
                : zeroY - 8;
          const tooltip =
            delta === null
              ? `${fullMonthLabel(item.month, locale)}: ${noPriorLabel}`
              : `${fullMonthLabel(item.month, locale)}: ${valueText}★ (${reviewsLabel(item.reviews)})`;
          return (
            <g key={item.month}>
              <title>{tooltip}</title>
              {hasDelta ? (
                <rect
                  x={cx - barW / 2}
                  y={y}
                  width={barW}
                  height={barH}
                  rx={3}
                  fill={color}
                />
              ) : (
                <circle cx={cx} cy={zeroY} r={2.5} fill={color} />
              )}
              <text
                x={cx}
                y={valueY}
                textAnchor="middle"
                fontSize="9.5"
                fontWeight="700"
                fill={color}
              >
                {valueText}
              </text>
              <text
                x={cx}
                y={height - 7}
                textAnchor="middle"
                fontSize="9.5"
                fill="var(--ui-ink-2)"
              >
                {monthLabel(item.month, locale)}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}

function GuardDailyChart({
  items,
  locale,
  ariaLabel,
  tooltip,
}: {
  items: Array<{ date: string; count: number }>;
  locale: string;
  ariaLabel: string;
  tooltip: (date: string, n: number) => string;
}) {
  const maxCount = Math.max(1, ...items.map((item) => item.count));
  return (
    <div>
      <div
        className="flex h-28 items-end gap-[2px] rounded-[6px] border-b border-[var(--ui-line)] pb-0.5"
        role="img"
        aria-label={ariaLabel}
      >
        {items.map((item) => {
          const heightPct = item.count
            ? Math.max(8, (item.count / maxCount) * 100)
            : 2;
          return (
            <div
              key={item.date}
              title={tooltip(dayLabel(item.date, locale), item.count)}
              className="flex h-full min-w-0 flex-1 items-end"
            >
              <span
                className={`block w-full rounded-t-[2px] ${
                  item.count > 0
                    ? "bg-[#3D1D6E] dark:bg-[#B89BE8]"
                    : "bg-[var(--ui-sunken)]"
                }`}
                style={{ height: `${heightPct}%` }}
              />
            </div>
          );
        })}
      </div>
      {items.length > 0 && (
        <div className="mt-1 flex justify-between text-[9.5px] text-[var(--ui-ink-2)]">
          <span>{dayLabel(items[0].date, locale)}</span>
          <span>{dayLabel(items[items.length - 1].date, locale)}</span>
        </div>
      )}
    </div>
  );
}

export default function RatingMovementSection({
  channelId,
  periodDelta,
  days,
}: {
  channelId: string | null;
  periodDelta: number | null;
  days: number;
}) {
  const { t, locale } = useI18n();
  const m = t.analytics.movement;
  const [months, setMonths] = useState<number>(6);
  const [guardDays, setGuardDays] = useState<number>(30);

  const movementQuery = useQuery({
    queryKey: queryKeys.analytics.ratingMovement(months, channelId),
    queryFn: () => fetchRatingMovement(months, channelId),
    staleTime: 60 * 1000,
  });
  const guardQuery = useQuery({
    queryKey: queryKeys.analytics.guardDaily(guardDays, channelId),
    queryFn: () => fetchGuardDailyChanges(guardDays, channelId),
    staleTime: 60 * 1000,
  });

  const movements = movementQuery.data?.months ?? [];
  const guardItems = guardQuery.data?.items ?? [];
  const guardTotal = guardQuery.data?.total ?? 0;
  const movementEntitlement = isEntitlementError(movementQuery.error)
    ? movementQuery.error
    : null;
  const guardEntitlement = isEntitlementError(guardQuery.error)
    ? guardQuery.error
    : null;
  const filterBtn = (active: boolean) =>
    `rounded-[6px] px-2 py-1 text-[10.5px] font-semibold outline-none transition focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-[var(--ui-ink)] ${
      active
        ? "bg-[var(--ui-ink)] text-[var(--ui-on-ink)]"
        : "text-[var(--ui-ink-2)] hover:text-[var(--ui-text)]"
    }`;

  return (
    <section
      id="rating-movement"
      aria-label={m.title}
      className="ui-card p-4 sm:p-5"
    >
      <div>
        <p className="text-[10px] font-bold uppercase tracking-[0.14em] text-[var(--ui-ink-2)]">
          {m.eyebrow}
        </p>
        <h3 className="mt-0.5 text-[14px] font-bold text-[var(--ui-text)]">
          {m.title}
        </h3>
        <p className="mt-0.5 max-w-3xl text-[11.5px] leading-relaxed text-[var(--ui-ink-2)]">
          {m.subtitle}
        </p>
      </div>

      {typeof periodDelta === "number" && periodDelta < 0 && (
        <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-[8px] border border-[#B42318]/25 bg-[#B42318]/[0.06] px-3 py-2.5">
          <div>
            <p className="text-[12.5px] font-bold text-[#B42318]">
              {(days === 30 ? m.dippedTitle : m.dippedTitlePeriod)(
                Math.abs(periodDelta).toFixed(2),
              )}
            </p>
            <p className="mt-0.5 text-[11px] text-[var(--ui-ink-2)]">
              {m.dippedDetail}
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <Link
              href="/dashboard/reviews"
              className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2.5 py-1.5 text-[11px] font-semibold text-[var(--ui-text)]"
            >
              {m.openReviews}
            </Link>
            <Link
              href="/dashboard/guard"
              className="rounded-[8px] bg-[var(--ui-ink)] px-2.5 py-1.5 text-[11px] font-semibold text-[var(--ui-on-ink)]"
            >
              {m.openGuard}
            </Link>
          </div>
        </div>
      )}

      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <div className="rounded-[8px] border border-[var(--ui-line)] p-3">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <h4 className="text-[12px] font-bold text-[var(--ui-text)]">
                {m.title}
              </h4>
              <p className="mt-0.5 text-[10.5px] leading-relaxed text-[var(--ui-ink-2)]">
                {m.ratingChartHint}
              </p>
            </div>
            <div
              className="flex rounded-[8px] bg-[var(--ui-sunken)] p-0.5"
              role="group"
              aria-label={m.monthsFilter}
            >
              {MONTH_FILTERS.map((n) => (
                <button
                  key={n}
                  type="button"
                  onClick={() => setMonths(n)}
                  aria-pressed={months === n}
                  className={filterBtn(months === n)}
                >
                  {m.monthsShort(n)}
                </button>
              ))}
            </div>
          </div>
          {movementQuery.isPending ? (
            <div
              className="mt-3 h-44 animate-pulse rounded-[8px] bg-[var(--ui-sunken)]"
              aria-hidden
            />
          ) : movementEntitlement ? (
            <PlanRequiredCard
              feature={movementEntitlement.feature ?? "analytics"}
              compact
              className="mt-3"
            />
          ) : movementQuery.isError ? (
            <div className="mt-3 rounded-[8px] border border-red-200 bg-red-50 px-3 py-2 text-[11.5px] text-red-700">
              {m.loadFailed}{" "}
              <button
                type="button"
                onClick={() => void movementQuery.refetch()}
                className="font-bold underline"
              >
                {m.retry}
              </button>
            </div>
          ) : movements.length === 0 ? (
            <p className="mt-3 rounded-[8px] bg-[var(--ui-sunken)] px-3 py-5 text-center text-[11.5px] text-[var(--ui-ink-2)]">
              {m.noMovement}
            </p>
          ) : (
            <div className="mt-2">
              <RatingMovementChart
                items={movements}
                locale={locale}
                ariaLabel={m.ratingChartAria}
                noPriorLabel={m.noPriorMonth}
                reviewsLabel={m.reviewsCount}
              />
              <div className="mt-1 flex flex-wrap items-center gap-3 text-[10px] font-semibold text-[var(--ui-ink-2)]">
                <span className="inline-flex items-center gap-1.5">
                  <span aria-hidden className="h-2 w-2 rounded-[2px] bg-[#0B6B47]" />
                  {m.legendUp}
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span aria-hidden className="h-2 w-2 rounded-[2px] bg-[#B42318]" />
                  {m.legendDown}
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span aria-hidden className="h-2 w-2 rounded-[2px] bg-[#6B7280]" />
                  {m.legendFlat}
                </span>
              </div>
            </div>
          )}
        </div>

        <div className="rounded-[8px] border border-[var(--ui-line)] p-3">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <h4 className="text-[12px] font-bold text-[var(--ui-text)]">
                {m.guardTitle}
              </h4>
              <p className="mt-0.5 text-[10.5px] leading-relaxed text-[var(--ui-ink-2)]">
                {m.guardSubtitle}
              </p>
            </div>
            <div
              className="flex rounded-[8px] bg-[var(--ui-sunken)] p-0.5"
              role="group"
              aria-label={m.guardDays(guardDays)}
            >
              {GUARD_FILTERS.map((n) => (
                <button
                  key={n}
                  type="button"
                  onClick={() => setGuardDays(n)}
                  aria-pressed={guardDays === n}
                  className={filterBtn(guardDays === n)}
                >
                  {m.guardDays(n)}
                </button>
              ))}
            </div>
          </div>
          {guardQuery.isPending ? (
            <div
              className="mt-3 h-32 animate-pulse rounded-[8px] bg-[var(--ui-sunken)]"
              aria-hidden
            />
          ) : guardEntitlement ? (
            <PlanRequiredCard
              feature={guardEntitlement.feature ?? "guard"}
              compact
              className="mt-3"
            />
          ) : guardQuery.isError ? (
            <div className="mt-3 rounded-[8px] border border-red-200 bg-red-50 px-3 py-2 text-[11.5px] text-red-700">
              {m.loadFailed}{" "}
              <button
                type="button"
                onClick={() => void guardQuery.refetch()}
                className="font-bold underline"
              >
                {m.retry}
              </button>
            </div>
          ) : (
            <div className="mt-3">
              <p className="mb-2 text-[11px] font-semibold text-[var(--ui-text)]">
                {m.guardTotal(guardTotal)}
              </p>
              {guardTotal === 0 ? (
                <p className="rounded-[8px] bg-[var(--ui-sunken)] px-3 py-5 text-center text-[11.5px] text-[var(--ui-ink-2)]">
                  {m.noGuardChanges}
                </p>
              ) : (
                <GuardDailyChart
                  items={guardItems}
                  locale={locale}
                  ariaLabel={m.guardAria}
                  tooltip={m.guardDayTooltip}
                />
              )}
              <Link
                href="/dashboard/guard"
                className="mt-3 inline-block text-[11px] font-semibold text-[var(--ui-text)] underline underline-offset-2"
              >
                {m.openGuard}
              </Link>
            </div>
          )}
        </div>
      </div>
    </section>
  );
}
