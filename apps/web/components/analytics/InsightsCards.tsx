"use client";

import Link from "next/link";
import type { InsightsCards, ThemeCard } from "@/lib/api-analytics";
import { FactSource } from "@/components/analytics/FactSource";
import { GBP_DASHBOARD_URL } from "@/lib/google-links";
import { useI18n } from "@/lib/i18n/I18nProvider";
import { timeAgo } from "@/lib/relative-time";

function Trend({ value }: { value: number | null }) {
  if (value === null) {
    return <span className="text-[10px] text-[var(--ui-ink-2)]">new</span>;
  }
  const up = value > 0;
  return (
    <span
      className={`inline-flex items-center gap-0.5 rounded-[8px] px-1.5 py-0.5 text-[10px] font-bold tabular-nums ${
        up
          ? "bg-[var(--ui-ink)] text-[var(--ui-on-ink)]"
          : "bg-[var(--ui-sunken)] text-[var(--ui-text)]"
      }`}
    >
      {up ? "+" : ""}
      {value}%
    </span>
  );
}

function themeLabel(name: string): string {
  return name.replace(/_/g, " ");
}

function ThemeRow({ theme }: { theme: ThemeCard }) {
  return (
    <li className="py-3 first:pt-1 last:pb-1">
      <div className="flex items-center gap-2">
        <span className="min-w-0 flex-1 truncate text-[12.5px] font-semibold capitalize text-[var(--ui-text)]">
          {theme.name}
        </span>
        <span className="shrink-0 text-[11px] tabular-nums text-[var(--ui-ink-2)]">
          {theme.mentions}
        </span>
        <Trend value={theme.trend_pct} />
      </div>
      <p className="mt-0.5 text-[10px] text-[var(--ui-ink-2)]">
        {theme.negative_pct}% negative
        {theme.top_location ? ` · mostly ${theme.top_location}` : ""}
      </p>
      {theme.quote && (
        <p className="mt-1 truncate text-[11px] italic text-[var(--ui-ink-2)]">
          &ldquo;{theme.quote}&rdquo;
        </p>
      )}
    </li>
  );
}

export default function InsightsCardsSection({
  cards,
  loading,
  googleConnected = false,
}: {
  cards: InsightsCards | null;
  loading: boolean;
  /** Whether a Google Business Profile is connected; gates the GBP link. */
  googleConnected?: boolean;
}) {
  const { t } = useI18n();
  if (loading && !cards) {
    return <div className="ui-card h-40 animate-pulse" aria-hidden />;
  }
  if (!cards) return null;

  const changed = cards.what_changed;
  const summary = cards.summary;
  const themes = cards.top_themes ?? [];
  const actions = cards.action_plan ?? [];
  const bullets = summary?.bullets ?? [];
  const analyzedAgo = timeAgo(summary?.analyzed_at);

  const lowReviews = changed?.low_reviews ?? 0;
  const priorLowReviews = changed?.prior_low_reviews ?? 0;
  const hasChanged =
    lowReviews > 0 ||
    priorLowReviews > 0 ||
    Boolean(changed?.theme) ||
    Boolean(changed?.example);
  const hasThemes = themes.length > 0;
  const hasSummary = bullets.length > 0;
  const hasActions = actions.length > 0;

  if (!hasChanged && !hasThemes && !hasSummary && !hasActions) {
    return null;
  }

  const topBoth = hasThemes && hasChanged;

  return (
    <div className="space-y-4 sm:space-y-5">
      {(hasThemes || hasChanged) && (
        <div
          className={
            topBoth
              ? "grid gap-4 sm:gap-5 lg:grid-cols-3"
              : "space-y-4 sm:space-y-5"
          }
        >
          {hasThemes && (
            <section
              aria-label="Top themes"
              className={`ui-card p-5 ${topBoth ? "lg:col-span-2" : ""}`}
            >
              <h3 className="text-[13px] font-bold text-[var(--ui-text)]">
                Top themes
              </h3>
              <p className="text-[11px] text-[var(--ui-ink-2)]">
                What customers talk about, with the count and a verbatim quote.
              </p>
              <ul className="mt-2 divide-y divide-[var(--ui-line)]">
                {themes.map((theme) => (
                  <ThemeRow key={theme.name} theme={theme} />
                ))}
              </ul>
              <FactSource
                source="Connected review text"
                detail={`last ${cards.days} days`}
                href={googleConnected ? GBP_DASHBOARD_URL : null}
                linkLabel={t.analytics.pulse.openGbpDashboard}
              />
            </section>
          )}

          {hasChanged && (
            <section aria-label="What changed this week" className="ui-card p-5">
              <h3 className="text-[13px] font-bold text-[var(--ui-text)]">
                What changed this week
              </h3>
              <p className="text-[11px] text-[var(--ui-ink-2)]">
                Low-star reviews vs the prior 7 days.
              </p>
              <div className="mt-4 flex items-baseline gap-2">
                <span className="font-display text-[30px] font-black leading-none tabular-nums text-[var(--ui-text)]">
                  {lowReviews}
                </span>
                <span className="text-[12px] font-semibold text-[var(--ui-ink-2)]">
                  low-star
                </span>
                <Trend
                  value={
                    priorLowReviews === 0
                      ? null
                      : Math.round(
                          ((lowReviews - priorLowReviews) / priorLowReviews) *
                            100,
                        )
                  }
                />
              </div>
              <p className="mt-1 text-[10px] text-[var(--ui-ink-2)]">
                prior week: {priorLowReviews}
              </p>
              {changed?.theme && (
                <p className="mt-3 text-[12px] text-[var(--ui-text)]">
                  Main theme:{" "}
                  <strong className="capitalize">
                    {themeLabel(changed.theme)}
                  </strong>
                  {changed.location ? ` · ${changed.location}` : ""}
                </p>
              )}
              {changed?.example && (
                <p className="mt-1 truncate text-[11px] italic text-[var(--ui-ink-2)]">
                  &ldquo;{changed.example}&rdquo;
                </p>
              )}
              <Link
                href="/dashboard/reviews?status=unanswered"
                className="mt-3 inline-block text-[11px] font-bold text-[var(--ui-text)] underline underline-offset-2"
              >
                Review the low-star reviews
              </Link>
              <FactSource
                source="Connected review ratings"
                detail="last 7 days vs the prior 7"
                href={googleConnected ? GBP_DASHBOARD_URL : null}
                linkLabel={t.analytics.pulse.openGbpDashboard}
              />
            </section>
          )}
        </div>
      )}

      {hasSummary && (
        <section aria-label="Summary with receipts" className="ui-card p-5">
          <h3 className="text-[13px] font-bold text-[var(--ui-text)]">
            Summary with receipts
          </h3>
          <p className="text-[11px] text-[var(--ui-ink-2)]">
            Generated from {summary.review_count} reviews · confidence:{" "}
            {summary.confidence}. Per-location response and rating health lives in Overview.
          </p>
          <ul className="mt-3 space-y-2">
            {bullets.map((bullet, index) => (
              <li
                key={index}
                className="flex items-start gap-2 text-[12px] text-[var(--ui-text)]"
              >
                <span className="mt-0.5 shrink-0 rounded-[8px] bg-[var(--ui-sunken)] px-1.5 py-0.5 text-[9px] font-bold tabular-nums text-[var(--ui-text)]">
                  n={bullet.n}
                </span>
                <span>{bullet.text}</span>
              </li>
            ))}
          </ul>
          <p className="mt-3 text-[10px] text-[var(--ui-ink-2)]">
            Data-derived, not a model narrative. Every bullet shows its
            count.
          </p>
          <FactSource
            source="Connected review text"
            detail={`${summary.review_count} reviews${
              analyzedAgo ? ` · computed ${analyzedAgo}` : ""
            }`}
            href={googleConnected ? GBP_DASHBOARD_URL : null}
            linkLabel={t.analytics.pulse.openGbpDashboard}
          />
        </section>
      )}

      {hasActions && (
        <section aria-label="Action plan" className="ui-card p-5">
          <div className="flex items-start justify-between gap-2">
            <div>
              <h3 className="text-[13px] font-bold text-[var(--ui-text)]">
                Action plan
              </h3>
              <p className="text-[11px] text-[var(--ui-ink-2)]">
                Tracked issues and their fixes, worst first.
              </p>
            </div>
            <Link
              href="/dashboard/reviews/issues"
              className="ui-btn shrink-0 rounded-[8px] bg-[var(--ui-ink)] px-2.5 py-1.5 text-[10px] font-bold text-[var(--ui-on-ink)]"
            >
              All issues
            </Link>
          </div>
          <ul className="mt-3 divide-y divide-[var(--ui-line)]">
            {actions.map((action) => (
              <li
                key={action.id}
                className="flex flex-wrap items-center gap-2 py-2.5 first:pt-0 last:pb-0"
              >
                <span
                  className={`shrink-0 rounded-[8px] px-1.5 py-0.5 text-[9px] font-bold uppercase ${
                    action.status === "in_progress"
                      ? "bg-[var(--ui-ink)] text-[var(--ui-on-ink)]"
                      : "bg-[var(--ui-sunken)] text-[var(--ui-text)]"
                  }`}
                >
                  {action.status.replace(/_/g, " ")}
                </span>
                <span className="min-w-0 flex-1 truncate text-[12px] font-semibold text-[var(--ui-text)]">
                  {action.title || themeLabel(action.subject)}
                </span>
                <span className="shrink-0 text-[10px] text-[var(--ui-ink-2)]">
                  {action.negative_count} complaints
                </span>
              </li>
            ))}
          </ul>
          <FactSource
            source="Sayvors issue tracker"
            detail="stored review issues, not a model score"
          />
        </section>
      )}
    </div>
  );
}
