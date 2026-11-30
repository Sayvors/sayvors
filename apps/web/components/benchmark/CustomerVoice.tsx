"use client";

import { useId, useMemo, useState, type KeyboardEvent } from "react";
import { useI18n } from "@/lib/i18n/I18nProvider";
import type {
  ReviewThemesResponse,
  SubjectReviews,
} from "@/lib/api-benchmark";
import ReviewKeywords from "@/components/benchmark/ReviewKeywords";
import ReviewResponseTable from "@/components/benchmark/ReviewResponseTable";

const FOCUS =
  "focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-[#3D1D6E]";
const INITIAL_REVIEWS = 40;
const REVIEW_STEP = 40;

type TabKey = "responses" | "reviews" | "themes";
type ReviewFilter = "all" | "positive" | "neutral" | "negative";

function ratingLabel(value: number | null): string {
  return value == null ? "—" : `${value}★`;
}

function ReviewList({ subjects }: { subjects: SubjectReviews[] }) {
  const { t, locale } = useI18n();
  const c = t.benchmark.compare;
  const [filter, setFilter] = useState<ReviewFilter>("all");
  const [visible, setVisible] = useState(INITIAL_REVIEWS);
  const dateFormat = useMemo(
    () =>
      new Intl.DateTimeFormat(locale === "ar" ? "ar-SA" : "en-US", {
        year: "numeric",
        month: "short",
        day: "numeric",
      }),
    [locale],
  );

  const rows = useMemo(
    () =>
      subjects.flatMap((subject) =>
        subject.reviews
          .filter((review) => filter === "all" || review.sentiment === filter)
          .map((review) => ({ subject, review })),
      ),
    [subjects, filter],
  );
  const shown = rows.slice(0, visible);

  if (!subjects.length) {
    return <p className="mt-4 text-[12px] text-[#3B2D5E]">{c.noDataAvailable}</p>;
  }

  return (
    <div className="mt-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div role="group" aria-label={c.reviews} className="flex flex-wrap gap-1.5">
          {(["all", "positive", "neutral", "negative"] as const).map((value) => {
            const active = value === filter;
            return (
              <button
                key={value}
                type="button"
                aria-pressed={active}
                onClick={() => {
                  setFilter(value);
                  setVisible(INITIAL_REVIEWS);
                }}
                className={`min-h-9 rounded-[8px] border px-3 text-[11px] font-semibold transition active:translate-y-[2px] active:scale-[0.98] ${FOCUS} ${
                  active
                    ? "border-[#3D1D6E] bg-[#3D1D6E] text-white"
                    : "border-[var(--ui-line)] bg-white text-[#3B2D5E] hover:bg-[#F4F2F7]"
                }`}
              >
                {value === "all"
                  ? c.all
                  : value === "positive"
                    ? c.positive
                    : value === "neutral"
                      ? c.natural
                      : c.negative}
              </button>
            );
          })}
        </div>
        <p className="text-[10px] text-[#6F6685]" role="status">
          {c.showingReviews(shown.length, rows.length)}
        </p>
      </div>

      {rows.length === 0 ? (
        <p className="mt-4 rounded-[8px] border border-dashed border-[var(--ui-line)] bg-[#FAFAFB] px-4 py-8 text-center text-[12px] text-[#3B2D5E]">
          {c.noDataInWindow}
        </p>
      ) : (
        <ul className="mt-3 grid gap-3 lg:grid-cols-2">
          {shown.map(({ subject, review }, index) => (
            <li
              key={`${subject.key}-${review.time ?? "none"}-${index}`}
              className="rounded-[8px] border border-[var(--ui-line)] bg-white p-3.5"
            >
              <article>
                <header className="flex flex-wrap items-start justify-between gap-2">
                  <div className="min-w-0">
                    <p className="truncate text-[11px] font-bold text-[#14101F]">
                      {review.author || c.reviewer}
                    </p>
                    <p className="mt-0.5 truncate text-[9px] font-semibold text-[#6F6685]">
                      {subject.name || subject.key}
                    </p>
                  </div>
                  <div className="flex shrink-0 items-center gap-2">
                    <span className="rounded-[8px] bg-[#F4F2F7] px-2 py-1 font-mono text-[10px] font-bold text-[#3B2D5E]">
                      {ratingLabel(review.rating)}
                    </span>
                    {review.time ? (
                      <time
                        dateTime={review.time}
                        className="font-mono text-[9px] text-[#6F6685]"
                      >
                        {dateFormat.format(new Date(review.time))}
                      </time>
                    ) : null}
                  </div>
                </header>
                <p dir="auto" className="mt-2 whitespace-pre-wrap text-[12px] leading-relaxed text-[#14101F]">
                  {review.text}
                </p>
                {review.answered && review.owner_answer ? (
                  <details className="mt-3 border-t border-[var(--ui-line)] pt-2">
                    <summary className={`cursor-pointer text-[10px] font-bold text-[#3D1D6E] ${FOCUS}`}>
                      {c.ownerReply}
                    </summary>
                    <p dir="auto" className="mt-2 whitespace-pre-wrap rounded-[8px] bg-[#F4F2F7] px-3 py-2 text-[11px] leading-relaxed text-[#3B2D5E]">
                      {review.owner_answer}
                    </p>
                  </details>
                ) : null}
              </article>
            </li>
          ))}
        </ul>
      )}

      {visible < rows.length ? (
        <button
          type="button"
          onClick={() => setVisible((count) => count + REVIEW_STEP)}
          className={`mt-3 inline-flex min-h-11 items-center rounded-[8px] border border-[#3D1D6E]/25 bg-white px-4 text-[11px] font-bold text-[#3D1D6E] transition active:translate-y-[2px] active:scale-[0.98] ${FOCUS}`}
        >
          {c.showMoreReviews}
        </button>
      ) : null}
    </div>
  );
}

/**
 * Customer evidence for the same admin window as the period table. Tabs are a
 * real ARIA tablist: one tab stop, arrow keys move inside, and each panel is
 * labelled by its tab. Responses, reviews and themes never resurrect lifetime
 * figures that belong in the hero.
 */
export default function CustomerVoice({
  subjects,
  themes,
  mainKey,
  windowLabel,
  reviewsLoading,
  reviewsError,
  onRetryReviews,
  themesLoading,
  themesFetching,
  themesError,
  onRetryThemes,
}: {
  subjects: SubjectReviews[];
  themes: ReviewThemesResponse | undefined;
  mainKey: string | null;
  windowLabel: string;
  reviewsLoading: boolean;
  reviewsError: unknown;
  onRetryReviews: () => void;
  themesLoading: boolean;
  themesFetching: boolean;
  themesError: unknown;
  onRetryThemes: () => void;
}) {
  const { t } = useI18n();
  const c = t.benchmark.compare;
  const titleId = useId();
  const [active, setActive] = useState<TabKey>("responses");
  const tabs: Array<{ key: TabKey; label: string }> = [
    { key: "responses", label: c.responsesTab },
    { key: "reviews", label: c.reviewsTab },
    { key: "themes", label: c.themesTab },
  ];

  function onKeyDown(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    let next = index;
    if (event.key === "ArrowRight") next = (index + 1) % tabs.length;
    else if (event.key === "ArrowLeft") next = (index - 1 + tabs.length) % tabs.length;
    else if (event.key === "Home") next = 0;
    else if (event.key === "End") next = tabs.length - 1;
    else return;
    event.preventDefault();
    setActive(tabs[next].key);
    document.getElementById(`voice-tab-${tabs[next].key}`)?.focus();
  }

  return (
    <section aria-labelledby={titleId} className="mt-4 rounded-[8px] border border-[var(--ui-line)] bg-white p-4 sm:p-5">
      <header className="max-w-3xl">
        <p className="text-[10px] font-bold uppercase tracking-[0.14em] text-[#B0338A]">
          {windowLabel}
        </p>
        <h2 id={titleId} className="mt-1 text-[18px] font-bold text-[#14101F]">
          {c.customerVoiceTitle}
        </h2>
        <p className="mt-1 text-[11px] leading-relaxed text-[#3B2D5E]">
          {c.customerVoiceDesc(windowLabel)}
        </p>
      </header>

      <div
        role="tablist"
        aria-label={c.customerVoiceTitle}
        className="mt-4 flex flex-wrap gap-1.5 border-b border-[var(--ui-line)] pb-3"
      >
        {tabs.map((tab, index) => {
          const selected = active === tab.key;
          return (
            <button
              key={tab.key}
              id={`voice-tab-${tab.key}`}
              role="tab"
              type="button"
              aria-selected={selected}
              aria-controls={`voice-panel-${tab.key}`}
              tabIndex={selected ? 0 : -1}
              onClick={() => setActive(tab.key)}
              onKeyDown={(event) => onKeyDown(event, index)}
              className={`min-h-10 rounded-[8px] border px-3 text-[11px] font-semibold transition active:translate-y-[2px] active:scale-[0.98] ${FOCUS} ${
                selected
                  ? "border-[#3D1D6E] bg-[#3D1D6E] text-white"
                  : "border-[var(--ui-line)] bg-white text-[#3B2D5E] hover:bg-[#F4F2F7]"
              }`}
            >
              {tab.label}
            </button>
          );
        })}
      </div>

      <div
        id="voice-panel-responses"
        role="tabpanel"
        aria-labelledby="voice-tab-responses"
        tabIndex={0}
        hidden={active !== "responses"}
        className="mt-1"
      >
        <ReviewResponseTable
          subjects={subjects}
          loading={reviewsLoading}
          error={reviewsError}
          onRetry={onRetryReviews}
          className="mt-3 overflow-hidden"
        />
      </div>

      <div
        id="voice-panel-reviews"
        role="tabpanel"
        aria-labelledby="voice-tab-reviews"
        tabIndex={0}
        hidden={active !== "reviews"}
        className="mt-1"
      >
        {reviewsError ? (
          <div role="alert" className="mt-4 rounded-[8px] border border-[#FF4F6E]/35 bg-white px-3 py-2">
            <p className="text-[12px] font-semibold text-[#B3123A]">{c.couldNotLoadReviewResponses}</p>
            <button
              type="button"
              onClick={onRetryReviews}
              className={`mt-2 inline-flex min-h-11 items-center rounded-[8px] border border-[#3D1D6E]/25 bg-white px-3 text-[11px] font-bold text-[#3D1D6E] ${FOCUS}`}
            >
              {t.common.retry}
            </button>
          </div>
        ) : reviewsLoading ? (
          <p className="mt-4 text-[12px] text-[#3B2D5E]">{t.common.loading}</p>
        ) : (
          <ReviewList subjects={subjects} />
        )}
      </div>

      <div
        id="voice-panel-themes"
        role="tabpanel"
        aria-labelledby="voice-tab-themes"
        tabIndex={0}
        hidden={active !== "themes"}
        className="mt-1"
      >
        <ReviewKeywords
          data={themes}
          mainKey={mainKey}
          loading={themesLoading}
          fetching={themesFetching}
          error={themesError}
          onRetry={onRetryThemes}
        />
      </div>
    </section>
  );
}
