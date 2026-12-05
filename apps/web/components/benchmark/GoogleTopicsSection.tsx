"use client";

import LocationTopics from "@/components/benchmark/LocationTopics";
import { sentimentShares } from "@/lib/benchmark-sentiment";
import { useI18n } from "@/lib/i18n/I18nProvider";
import type { ComparisonSubject, ReviewTopicsResponse } from "@/lib/api-benchmark";

/** Google review topics with per-topic sentiment, kept near the top of the
 *  compare page: it is the most actionable signal after the AI summary.
 *
 *  Same admin review window as the other compare cards. Topic names come from
 *  Google; Sayvors only measures sentiment from the reviews in the window.
 */
export default function GoogleTopicsSection({
  subjects,
  mainKey,
  topicsData,
  topicsLoading,
  topicsFetching,
  topicsError,
  onRetryTopics,
}: {
  subjects: ComparisonSubject[];
  mainKey: string | null;
  topicsData?: ReviewTopicsResponse;
  topicsLoading?: boolean;
  topicsFetching?: boolean;
  topicsError?: unknown;
  onRetryTopics?: () => void;
}) {
  const { t } = useI18n();
  const c = t.benchmark.compare;

  return (
    <section
      aria-labelledby="google-topics-title"
      className="mt-4 rounded-[8px] border border-[var(--ui-line)] bg-white p-4 sm:p-5"
    >
      <div className="mb-2">
        <h2 id="google-topics-title" className="text-[14px] font-bold text-[#14101F]">
          {c.googleTopicsTitle}
        </h2>
        <p className="mt-0.5 text-[11px] leading-relaxed text-[#3B2D5E]">
          {c.googleTopicsDesc}
        </p>
      </div>
      <LocationTopics
        key={`topics-${subjects.map((s) => s.key).join("|")}`}
        data={topicsData}
        mainKey={mainKey}
        loading={topicsLoading ?? false}
        fetching={topicsFetching ?? false}
        error={topicsError}
        onRetry={onRetryTopics ?? (() => {})}
        cumulative={Object.fromEntries(
          subjects.map((s) => [s.key, sentimentShares(s)]),
        )}
        embedded
      />
    </section>
  );
}
