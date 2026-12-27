"use client";

import { useCallback, useEffect, useState } from "react";
import {
  fetchReviewFeedback,
  type ReviewFeedbackItem,
  type ReviewFeedbackList,
} from "@/lib/api-analytics";
import PlanRequiredCard from "@/components/billing/PlanRequiredCard";
import { useFeatureEnabled } from "@/lib/use-feature";
import { useI18n } from "@/lib/i18n/I18nProvider";

const PAGE = 25;

export default function ReviewFeedbackPanel({
  showIntro = true,
}: {
  /** Hide the card title/body when the page already renders its own header. */
  showIntro?: boolean;
} = {}) {
  const { t, locale } = useI18n();
  const l = t.reviews.log;
  const reviewRequestsAllowed = useFeatureEnabled("review_requests");
  const dateLocale = locale === "ar" ? "ar-SA-u-nu-latn" : "en-US";
  const fmt = (n: number) => new Intl.NumberFormat(dateLocale).format(n);

  const [data, setData] = useState<ReviewFeedbackList | null>(null);
  const [rating, setRating] = useState("");
  const [offset, setOffset] = useState(0);
  const [busy, setBusy] = useState(false);
  const [loadError, setLoadError] = useState(false);

  const load = useCallback(async () => {
    setBusy(true);
    setLoadError(false);
    try {
      const res = await fetchReviewFeedback({
        rating: rating ? Number(rating) : undefined,
        limit: PAGE,
        offset,
      });
      setData(res);
    } catch {
      setLoadError(true);
    } finally {
      setBusy(false);
    }
  }, [rating, offset]);

  useEffect(() => {
    void load();
  }, [load]);

  const summary = data?.summary;
  const total = data?.total ?? 0;
  const showPrev = offset > 0;
  const showNext = offset + PAGE < total;

  if (reviewRequestsAllowed === false) {
    return <PlanRequiredCard feature="review_requests" />;
  }

  return (
    <section className="rounded-[8px] border border-[#3d1d6e]/10 bg-white p-5 dark:border-fog/[0.08] dark:bg-ink">
      <div className="flex flex-wrap items-start justify-between gap-2">
        {showIntro ? (
          <div>
            <h3 className="text-[14px] font-bold text-[#3d1d6e] dark:text-fog">
              {l.feedbackTitle}
            </h3>
            <p className="mt-0.5 text-[11px] text-[#3d1d6e]/50 dark:text-fog/50">
              {l.feedbackBody}
            </p>
          </div>
        ) : null}
        <select
          value={rating}
          onChange={(e) => {
            setRating(e.target.value);
            setOffset(0);
          }}
          aria-label={l.feedbackFilter}
          className={`rounded-[8px] border border-[#3d1d6e]/15 bg-white px-3 py-2 text-[12px] text-[#3d1d6e] dark:border-fog/[0.1] dark:bg-ink dark:text-fog ${
            showIntro ? "" : "ms-auto"
          }`}
        >
          <option value="">{l.feedbackAllRatings}</option>
          {[5, 4, 3, 2, 1].map((star) => (
            <option key={star} value={String(star)}>
              {star}★
            </option>
          ))}
        </select>
      </div>

      {summary ? (
        <div className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-4">
          <div className="rounded-[8px] bg-[#f3f0ff] px-3 py-2.5 dark:bg-fog/[0.05]">
            <p className="text-[10px] font-semibold uppercase tracking-wide text-[#3d1d6e]/45 dark:text-fog/45">
              {l.feedbackAvg}
            </p>
            <p className="mt-1 font-display text-[20px] font-bold leading-none text-[#3d1d6e] dark:text-fog">
              {summary.average_rating !== null
                ? `${summary.average_rating.toFixed(1)}★`
                : "—"}
            </p>
          </div>
          <div className="rounded-[8px] bg-[#f3f0ff] px-3 py-2.5 dark:bg-fog/[0.05]">
            <p className="text-[10px] font-semibold uppercase tracking-wide text-[#3d1d6e]/45 dark:text-fog/45">
              {l.feedbackResponses}
            </p>
            <p className="mt-1 font-display text-[20px] font-bold leading-none text-[#3d1d6e] dark:text-fog">
              {fmt(summary.total_responses)}
            </p>
          </div>
          <div className="rounded-[8px] bg-[#f3f0ff] px-3 py-2.5 dark:bg-fog/[0.05]">
            <p className="text-[10px] font-semibold uppercase tracking-wide text-[#3d1d6e]/45 dark:text-fog/45">
              {l.feedbackPrivate}
            </p>
            <p className="mt-1 font-display text-[20px] font-bold leading-none text-[#3d1d6e] dark:text-fog">
              {fmt(summary.feedback_count)}
            </p>
          </div>
          <div className="rounded-[8px] bg-[#f3f0ff] px-3 py-2.5 dark:bg-fog/[0.05]">
            <p className="text-[10px] font-semibold uppercase tracking-wide text-[#3d1d6e]/45 dark:text-fog/45">
              {l.feedbackGoogle}
            </p>
            <p className="mt-1 font-display text-[20px] font-bold leading-none text-[#3d1d6e] dark:text-fog">
              {fmt(summary.google_click_count)}
            </p>
          </div>
        </div>
      ) : null}

      {loadError ? (
        <div className="mt-3 flex items-center justify-between gap-2 rounded-[8px] border border-coral/20 bg-coral/5 px-3 py-2 text-[11px] text-coral">
          <span>{l.feedbackLoadFailed}</span>
          <button
            type="button"
            onClick={() => void load()}
            className="font-bold underline"
          >
            {l.retry}
          </button>
        </div>
      ) : null}

      <ul className="mt-4 divide-y divide-[#3d1d6e]/10 dark:divide-fog/[0.07]">
        {!data || data.items.length === 0 ? (
          <li className="py-6 text-center text-[12px] text-[#3d1d6e]/45 dark:text-fog/45">
            {busy ? l.loading : l.feedbackEmpty}
          </li>
        ) : (
          data.items.map((item: ReviewFeedbackItem) => (
            <li key={item.id} className="py-3 first:pt-0 last:pb-0">
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                <span className="inline-flex items-center gap-0.5 rounded-full bg-[#fff4cc] px-2 py-0.5 text-[11px] font-bold text-[#3d1d6e] dark:bg-[#fbbc05]/15 dark:text-[#fbbc05]">
                  {item.rating}★
                </span>
                <span className="text-[12px] font-semibold text-[#3d1d6e] dark:text-fog">
                  {item.contact_name || item.contact || l.feedbackContactUnknown}
                </span>
                {item.location_name ? (
                  <span className="text-[11px] text-[#3d1d6e]/45 dark:text-fog/45">
                    · {item.location_name}
                  </span>
                ) : null}
                <span className="ml-auto text-[10px] text-[#3d1d6e]/40 dark:text-fog/40">
                  {new Date(item.created_at).toLocaleDateString(dateLocale)}
                </span>
              </div>
              {item.feedback ? (
                <p className="mt-1.5 whitespace-pre-wrap break-words rounded-[8px] bg-[#f3f0ff] px-3 py-2 text-[12px] leading-5 text-[#3d1d6e]/75 dark:bg-fog/[0.05] dark:text-fog/75">
                  {item.feedback}
                </p>
              ) : null}
              <div className="mt-1 flex flex-wrap gap-x-3 text-[10px] text-[#3d1d6e]/40 dark:text-fog/40">
                {item.feedback_submitted_at ? <span>{l.feedbackPrivateNote}</span> : null}
                {item.google_clicked_at ? <span>{l.feedbackGoogleClick}</span> : null}
              </div>
            </li>
          ))
        )}
      </ul>

      {(showPrev || showNext) && (
        <div className="mt-3 flex items-center justify-between border-t border-[#3d1d6e]/10 pt-2 text-[10px] text-[#3d1d6e]/50 dark:border-fog/[0.08] dark:text-fog/50">
          <button
            type="button"
            onClick={() => setOffset(Math.max(0, offset - PAGE))}
            disabled={!showPrev || busy}
            className="rounded-[8px] border border-[#3d1d6e]/15 px-2.5 py-1.5 font-bold disabled:opacity-40 dark:border-fog/[0.1]"
          >
            {l.prev}
          </button>
          <span>
            {l.range
              .replace("{a}", fmt(total ? offset + 1 : 0))
              .replace("{b}", fmt(Math.min(offset + PAGE, total)))
              .replace("{total}", fmt(total))}
          </span>
          <button
            type="button"
            onClick={() => setOffset(offset + PAGE)}
            disabled={!showNext || busy}
            className="rounded-[8px] border border-[#3d1d6e]/15 px-2.5 py-1.5 font-bold disabled:opacity-40 dark:border-fog/[0.1]"
          >
            {l.next}
          </button>
        </div>
      )}
    </section>
  );
}
