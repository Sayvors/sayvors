"use client";

import Link from "next/link";
import type { InsightsCards, ThemeCard } from "@/lib/api-analytics";
import { FactSource } from "@/components/analytics/FactSource";
import { GBP_DASHBOARD_URL } from "@/lib/google-links";
import { useI18n } from "@/lib/i18n/I18nProvider";
import { timeAgo } from "@/lib/relative-time";
import { reviewTermLabel } from "@/lib/review-terms";

function Trend({ value, newLabel }: { value: number | null; newLabel: string }) {
  if (value === null) {
    return <span className="text-[10px] text-[var(--ui-ink-2)]">{newLabel}</span>;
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

function themeLabel(name: string, locale: string): string {
  return reviewTermLabel(name.replace(/_/g, " "), locale);
}

function ThemeRow({ theme }: { theme: ThemeCard }) {
  const { t, locale } = useI18n();
  const copy = t.analytics.insights;
  return (
    <li className="py-3 first:pt-1 last:pb-1">
      <div className="flex items-center gap-2">
        <span className="min-w-0 flex-1 truncate text-[12.5px] font-semibold capitalize text-[var(--ui-text)]">
          {themeLabel(theme.name, locale)}
        </span>
        <span className="shrink-0 text-[11px] tabular-nums text-[var(--ui-ink-2)]">
          {theme.mentions}
        </span>
        <Trend value={theme.trend_pct} newLabel={copy.badgeNew} />
      </div>
      <p className="mt-0.5 text-[10px] text-[var(--ui-ink-2)]">
        {copy.negativePct.replace("{n}", String(theme.negative_pct))}
        {theme.top_location ? ` · ${copy.mostlyLocation.replace("{location}", theme.top_location)}` : ""}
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
  const { t, locale } = useI18n();
  const copy = t.analytics.insights;
  if (loading && !cards) {
    return <div className="ui-card h-40 animate-pulse" aria-hidden />;
  }
  if (!cards) return null;

  const changed = cards.what_changed;
  const summary = cards.summary;
  const themes = cards.top_themes ?? [];
  const actions = cards.action_plan ?? [];
  const bullets = summary?.bullets ?? [];
  const analyzedAgo = timeAgo(summary?.analyzed_at, locale);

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
              aria-label={copy.topThemes}
              className={`ui-card p-5 ${topBoth ? "lg:col-span-2" : ""}`}
            >
              <h3 className="text-[13px] font-bold text-[var(--ui-text)]">
                {copy.topThemes}
              </h3>
              <p className="text-[11px] text-[var(--ui-ink-2)]">
                {copy.topThemesBody}
              </p>
              <ul className="mt-2 divide-y divide-[var(--ui-line)]">
                {themes.map((theme) => (
                  <ThemeRow key={theme.name} theme={theme} />
                ))}
              </ul>
              <FactSource
                source={copy.connectedReviewText}
                detail={copy.lastNDays(cards.days)}
                href={googleConnected ? GBP_DASHBOARD_URL : null}
                linkLabel={t.analytics.pulse.openGbpDashboard}
              />
            </section>
          )}

          {hasChanged && (
            <section aria-label={copy.whatChangedThisWeek} className="ui-card p-5">
              <h3 className="text-[13px] font-bold text-[var(--ui-text)]">
                {copy.whatChangedThisWeek}
              </h3>
              <p className="text-[11px] text-[var(--ui-ink-2)]">
                {copy.lowStarVsPrior}
              </p>
              <div className="mt-4 flex items-baseline gap-2">
                <span className="font-display text-[30px] font-black leading-none tabular-nums text-[var(--ui-text)]">
                  {lowReviews}
                </span>
                <span className="text-[12px] font-semibold text-[var(--ui-ink-2)]">
                  {copy.lowStar}
                </span>
                <Trend
                  newLabel={copy.badgeNew}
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
                {copy.priorWeek.replace("{n}", String(priorLowReviews))}
              </p>
              {changed?.theme && (
                <p className="mt-3 text-[12px] text-[var(--ui-text)]">
                  {copy.mainTheme}{" "}
                  <strong className="capitalize">
                    {themeLabel(changed.theme, locale)}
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
                {copy.reviewLowStar}
              </Link>
              <FactSource
                source={copy.connectedReviewRatings}
                detail={copy.last7VsPrior7}
                href={googleConnected ? GBP_DASHBOARD_URL : null}
                linkLabel={t.analytics.pulse.openGbpDashboard}
              />
            </section>
          )}
        </div>
      )}

      {hasSummary && (
        <section aria-label={copy.summaryTitle} className="ui-card p-5">
          <h3 className="text-[13px] font-bold text-[var(--ui-text)]">
            {copy.summaryTitle}
          </h3>
          <p className="text-[11px] text-[var(--ui-ink-2)]">
            {copy.summaryGenerated
              .replace("{n}", String(summary.review_count))
              .replace("{c}", String(summary.confidence))}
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
            {copy.dataDerived}
          </p>
          <FactSource
            source={copy.connectedReviewText}
            detail={`${copy.reviewsCount.replace("{n}", String(summary.review_count))}${
              analyzedAgo ? ` · ${copy.computedAt.replace("{when}", analyzedAgo)}` : ""
            }`}
            href={googleConnected ? GBP_DASHBOARD_URL : null}
            linkLabel={t.analytics.pulse.openGbpDashboard}
          />
        </section>
      )}

      {hasActions && (
        <section aria-label={copy.actionPlan} className="ui-card p-5">
          <div className="flex items-start justify-between gap-2">
            <div>
              <h3 className="text-[13px] font-bold text-[var(--ui-text)]">
                {copy.actionPlan}
              </h3>
              <p className="text-[11px] text-[var(--ui-ink-2)]">
                {copy.actionPlanBody}
              </p>
            </div>
            <Link
              href="/dashboard/reviews/issues"
              className="ui-btn shrink-0 rounded-[8px] bg-[var(--ui-ink)] px-2.5 py-1.5 text-[10px] font-bold text-[var(--ui-on-ink)]"
            >
              {copy.allIssues}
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
                  {action.status === "in_progress"
                    ? copy.statusInProgress
                    : action.status === "resolved"
                      ? copy.statusResolved
                      : action.status === "open"
                        ? copy.statusOpen
                        : action.status.replace(/_/g, " ")}
                </span>
                <span className="min-w-0 flex-1 truncate text-[12px] font-semibold text-[var(--ui-text)]">
                  {action.title || themeLabel(action.subject, locale)}
                </span>
                <span className="shrink-0 text-[10px] text-[var(--ui-ink-2)]">
                  {copy.complaintsCount.replace("{n}", String(action.negative_count))}
                </span>
              </li>
            ))}
          </ul>
          <FactSource
            source={copy.sayvorsIssueTracker}
            detail={copy.storedReviewIssues}
          />
        </section>
      )}
    </div>
  );
}
