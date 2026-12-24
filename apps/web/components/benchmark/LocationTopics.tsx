"use client";

import { useId, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import LogoLoader from "@/components/LogoLoader";
import {
  addFocusedKeyword,
  fetchFocusedKeywords,
  fetchTopicLabels,
  type ReviewTopicSubject,
  type ReviewTopicsResponse,
} from "@/lib/api-benchmark";
import { getEntitlements } from "@/lib/api-billing";
import { useI18n } from "@/lib/i18n/I18nProvider";
import { canAccess } from "@/lib/permissions";
import { queryKeys } from "@/lib/query-keys";
import { useTeamContext } from "@/lib/use-team-context";
import type { Dict } from "@/lib/i18n/en";
import { topicLabelWithArabic } from "@/lib/topic-translations";

const FOCUS =
  "focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-[#3D1D6E]";
const VISIBLE_TOPICS = 8;

const COLORS = {
  positive: "#8FC9A9",
  neutral: "#C7C2D0",
  negative: "#E2A1B2",
} as const;

function roleLabel(
  subject: ReviewTopicSubject,
  mainKey: string | null,
  c: Dict["benchmark"]["compare"],
): string {
  if (subject.key !== mainKey) return subject.kind === "own" ? c.yourLocation : c.googleListing;
  return subject.kind === "own" ? c.yourBusiness : c.selectedBusiness;
}

function shares(topic: ReviewTopicSubject["topics"][number]) {
  const total = Math.max(1, topic.total);
  return {
    positive: Math.round((topic.positive / total) * 100),
    neutral: Math.round((topic.neutral / total) * 100),
    negative: Math.round((topic.negative / total) * 100),
  };
}

type TopicSort = "discussed" | "negative" | "positive" | "negativeShare" | "positiveShare";

function sortTopics(topics: ReviewTopicSubject["topics"], sortBy: TopicSort) {
  const rows = [...topics];
  const byTotal = (a: ReviewTopicSubject["topics"][number], b: ReviewTopicSubject["topics"][number]) =>
    b.total - a.total || a.keyword.localeCompare(b.keyword);
  const share = (value: number, total: number) => (total > 0 ? value / total : 0);
  rows.sort((a, b) => {
    if (sortBy === "negative") return b.negative - a.negative || byTotal(a, b);
    if (sortBy === "positive") return b.positive - a.positive || byTotal(a, b);
    if (sortBy === "negativeShare")
      return share(b.negative, b.total) - share(a.negative, a.total) || byTotal(a, b);
    if (sortBy === "positiveShare")
      return share(b.positive, b.total) - share(a.positive, a.total) || byTotal(a, b);
    return byTotal(a, b);
  });
  return rows;
}

function sortSubjects(
  subjects: ReviewTopicSubject[],
  sortBy: TopicSort,
  cumulative?: Record<string, { positive: number; neutral: number; negative: number } | null>,
) {
  const rows = [...subjects];
  const score = (subject: ReviewTopicSubject) => cumulative?.[subject.key] ?? null;
  rows.sort((a, b) => {
    const sa = score(a);
    const sb = score(b);
    const aPos = sa?.positive ?? -1;
    const bPos = sb?.positive ?? -1;
    const aNeg = sa?.negative ?? -1;
    const bNeg = sb?.negative ?? -1;
    const aTotal = a.sample_size ?? 0;
    const bTotal = b.sample_size ?? 0;
    if (sortBy === "negative") return bNeg - aNeg || bTotal - aTotal;
    if (sortBy === "positive") return bPos - aPos || bTotal - aTotal;
    if (sortBy === "negativeShare") return bNeg - aNeg || bTotal - aTotal;
    if (sortBy === "positiveShare") return bPos - aPos || bTotal - aTotal;
    return bTotal - aTotal || (a.name ?? a.key).localeCompare(b.name ?? b.key);
  });
  return rows;
}

/** Add/added toggle that puts a Google topic on the tenant's radar. */
function FocusButton({
  keyword,
  tracked,
  full,
  busy,
  copy,
  onAdd,
}: {
  keyword: string;
  tracked: boolean;
  full: boolean;
  busy: boolean;
  copy: Dict["benchmark"]["compare"];
  onAdd: () => void;
}) {
  const label = tracked
    ? copy.focusedAdded.replace("{keyword}", keyword)
    : full
      ? copy.focusedFull
      : copy.focusedAdd.replace("{keyword}", keyword);
  return (
    <button
      type="button"
      onClick={onAdd}
      disabled={tracked || full || busy}
      aria-label={label}
      title={label}
      className={`inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-[6px] border transition ${FOCUS} ${
        tracked
          ? "border-[#2E9E5B]/25 bg-[#E6F4EA] text-[#1B7A43]"
          : "border-[var(--ui-line)] bg-white text-[#3D1D6E] hover:bg-[#F4F2F7] disabled:opacity-40"
      }`}
    >
      {tracked ? (
        <svg viewBox="0 0 16 16" fill="none" className="h-3.5 w-3.5" aria-hidden>
          <path
            d="M3.5 8.5l3 3 6-7"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
      ) : busy ? (
        <svg viewBox="0 0 24 24" fill="none" className="h-3 w-3 animate-spin" aria-hidden>
          <circle cx="12" cy="12" r="9" stroke="currentColor" strokeWidth="3" className="opacity-25" />
          <path d="M21 12a9 9 0 0 0-9-9" stroke="currentColor" strokeWidth="3" strokeLinecap="round" />
        </svg>
      ) : (
        <svg viewBox="0 0 16 16" fill="none" className="h-3.5 w-3.5" aria-hidden>
          <path d="M8 3v10M3 8h10" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
        </svg>
      )}
    </button>
  );
}

/**
 * Google's own review topics, recounted against the admin window. The topic
 * names come from Maps; the sentiment proportions come from Sayvors' bounded
 * reviews, so the chart cannot present lifetime topic counts as period data.
 */
export default function LocationTopics({
  data,
  mainKey,
  loading,
  fetching,
  error,
  onRetry,
  cumulative,
  embedded = false,
}: {
  data: ReviewTopicsResponse | undefined;
  mainKey: string | null;
  loading: boolean;
  fetching: boolean;
  error: unknown;
  onRetry: () => void;
  cumulative?: Record<string, { positive: number; neutral: number; negative: number } | null>;
  embedded?: boolean;
}) {
  const { t, locale } = useI18n();
  const isArabic = locale.toLowerCase().startsWith("ar");
  const allKeywords = useMemo(
    () =>
      Array.from(
        new Set(
          (data?.subjects ?? []).flatMap((s) => s.topics.map((x) => x.keyword)),
        ),
      ),
    [data],
  );
  // AI labels, cached 30 days server-side; the static map covers the gap.
  const labelsQuery = useQuery({
    queryKey: ["benchmark", "topic-labels", allKeywords.join("|")],
    queryFn: () => fetchTopicLabels(allKeywords),
    enabled: isArabic && allKeywords.length > 0,
    staleTime: 30 * 24 * 60 * 60 * 1000,
    retry: false,
  });
  const aiLabels = labelsQuery.data ?? {};
  const b = t.benchmark;
  const c = t.benchmark.compare;
  const titleId = useId();
  const queryClient = useQueryClient();
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [sortBy, setSortBy] = useState<TopicSort>("discussed");
  const [savingKeyword, setSavingKeyword] = useState<string | null>(null);
  const [addError, setAddError] = useState<string | null>(null);
  const entitlementsQuery = useQuery({
    queryKey: queryKeys.billing.entitlements(),
    queryFn: getEntitlements,
  });
  const teamContextQuery = useTeamContext();
  const canTrackFocused =
    entitlementsQuery.data?.features?.benchmarking === true &&
    canAccess(teamContextQuery.data, "benchmark.view");
  const focusedQuery = useQuery({
    queryKey: ["benchmark", "focused-keywords"],
    queryFn: fetchFocusedKeywords,
    enabled: canTrackFocused,
  });
  const tracked = new Set(
    (focusedQuery.data ?? []).map((item) => item.keyword.toLocaleLowerCase()),
  );
  const focusedFull = tracked.size >= 10;

  async function addTopic(keyword: string) {
    if (!canTrackFocused || savingKeyword || focusedFull) return;
    setSavingKeyword(keyword);
    setAddError(null);
    try {
      await addFocusedKeyword(keyword);
      await queryClient.invalidateQueries({
        queryKey: ["benchmark", "focused-keywords"],
      });
    } catch (e) {
      setAddError(e instanceof Error ? e.message : c.focusedAddFailed);
    } finally {
      setSavingKeyword(null);
    }
  }
  const subjects = data?.subjects ?? [];
  const sortedSubjects = sortSubjects(subjects, sortBy, cumulative);
  const windowLabel = data?.window_label ?? "";
  const sortOptions: Array<{ value: TopicSort; label: string }> = [
    { value: "discussed", label: c.topicSortDiscussed },
    { value: "negative", label: c.topicSortNegative },
    { value: "positive", label: c.topicSortPositive },
    { value: "negativeShare", label: c.topicSortNegativeShare },
    { value: "positiveShare", label: c.topicSortPositiveShare },
  ];

  const content = (
    <>
      {error ? (
        <div role="alert" className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-[8px] border border-[#FF4F6E]/35 bg-white px-3 py-2">
          <p className="text-[11px] font-semibold text-[#B3123A]">{c.googleTopicsError}</p>
          <button
            type="button"
            onClick={onRetry}
            className={`inline-flex min-h-11 items-center rounded-[8px] border border-[#3D1D6E]/25 bg-white px-3 text-[10px] font-bold text-[#3D1D6E] ${FOCUS}`}
          >
            {t.common.retry}
          </button>
        </div>
      ) : null}

      {addError ? (
        <p
          role="alert"
          className="mt-3 rounded-[8px] border border-[#FF4F6E]/35 bg-white px-3 py-2 text-[11px] font-semibold text-[#B3123A]"
        >
          {addError}
        </p>
      ) : null}

      {loading ? (
        <div className="mt-3 flex justify-center rounded-[8px] border border-[var(--ui-line)] bg-white px-4 py-10">
          <LogoLoader size={36} label={c.googleTopicsLoading} showText />
        </div>
      ) : data ? (
        <>
          {!embedded ? (
            <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[10px] font-semibold text-[#3B2D5E]">
              <span className="inline-flex items-center gap-1.5">
                <span aria-hidden className="h-2 w-2 rounded-full" style={{ background: COLORS.positive }} />
                {b.sentimentPositive}
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span aria-hidden className="h-2 w-2 rounded-full" style={{ background: COLORS.neutral }} />
                {b.sentimentNeutral}
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span aria-hidden className="h-2 w-2 rounded-full" style={{ background: COLORS.negative }} />
                {b.sentimentNegative}
              </span>
            </div>
          ) : null}

          {subjects.length === 0 ? (
            <p className="mt-3 rounded-[8px] border border-dashed border-[var(--ui-line)] bg-white px-4 py-6 text-center text-[12px] text-[#3B2D5E]">
              {c.noDataAvailable}
            </p>
          ) : (
            <>
              <div className="mt-3 flex flex-wrap items-center gap-2">
                <label htmlFor="topic-sort" className="text-[11px] font-semibold text-[#3B2D5E]">
                  {c.topicSortLabel}
                </label>
                <select
                  id="topic-sort"
                  value={sortBy}
                  onChange={(e) => setSortBy(e.target.value as TopicSort)}
                  className={`min-h-9 rounded-[8px] border border-[var(--ui-line)] bg-white px-3 text-[11px] font-semibold text-[#14101F] ${FOCUS}`}
                >
                  {sortOptions.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </div>
              <div className="mt-3 grid gap-3 [grid-template-columns:repeat(auto-fit,minmax(280px,1fr))]">
              {sortedSubjects.map((subject) => {
                const isExpanded = expanded[subject.key] === true;
                const sortedTopics = sortTopics(subject.topics, sortBy);
                const visible = isExpanded
                  ? sortedTopics
                  : sortedTopics.slice(0, VISIBLE_TOPICS);
                return (
                  <article
                    key={subject.key}
                    aria-labelledby={`topic-location-${subject.key}`}
                    className={`rounded-[8px] border bg-white p-4 ${
                      subject.key === mainKey ? "border-[#3D1D6E]/35" : "border-[var(--ui-line)]"
                    }`}
                  >
                    <header className="border-b border-[var(--ui-line)] pb-3">
                      <h3
                        id={`topic-location-${subject.key}`}
                        dir="auto"
                        className="truncate text-[13px] font-bold text-[#14101F]"
                        title={subject.name ?? undefined}
                      >
                        {subject.name ?? subject.key}
                      </h3>
                      <p className="mt-0.5 text-[9px] font-semibold text-[#6F6685]">
                        {roleLabel(subject, mainKey, c)}
                      </p>
                    </header>



                    {subject.status === "unavailable" ? (
                      <p className="mt-3 text-[11px] text-[#6F6685]">{c.googleTopicsUnavailable}</p>
                    ) : subject.topics.length === 0 ? (
                      <p className="mt-3 text-[11px] leading-relaxed text-[#6F6685]">
                        {subject.sample_size === 0 ? c.noDataInWindow : c.googleTopicsEmpty}
                      </p>
                    ) : (
                      <>
                        <div className="mt-3 space-y-3">
                          {visible.map((topic) => {
                            const share = shares(topic);
                            const aria = `${topic.keyword}: ${share.positive}% ${b.sentimentPositive}, ${share.neutral}% ${b.sentimentNeutral}, ${share.negative}% ${b.sentimentNegative}`;
                            const isTracked = tracked.has(
                              topic.keyword.toLocaleLowerCase(),
                            );
                            return (
                              <div key={topic.id}>
                                <div className="flex items-start justify-between gap-2">
                                  <p dir="auto" className="break-words text-[13px] font-semibold leading-snug text-[#14101F]">
                                    {topicLabelWithArabic(topic.keyword, locale, aiLabels)}
                                  </p>
                                  {canTrackFocused ? (
                                    <FocusButton
                                      keyword={topic.keyword}
                                      tracked={isTracked}
                                      full={focusedFull}
                                      busy={savingKeyword === topic.keyword}
                                      copy={c}
                                      onAdd={() => void addTopic(topic.keyword)}
                                    />
                                  ) : null}
                                </div>
                                <div
                                  role="img"
                                  aria-label={aria}
                                  style={{
                                    display: "flex",
                                    height: 16,
                                    gap: 1,
                                    marginTop: 7,
                                    overflow: "hidden",
                                    borderRadius: 2,
                                    background: "#F7F6FA",
                                  }}
                                >
                                  {share.positive > 0 ? (
                                    <span
                                      data-segment="positive"
                                      style={{ width: `${share.positive}%`, background: COLORS.positive, display: "flex", alignItems: "center", justifyContent: "center", minWidth: 0 }}
                                    >
                                      {share.positive >= 10 ? <span style={{ fontSize: 9, fontWeight: 700, color: "#14101F", lineHeight: 1 }}>{share.positive}%</span> : null}
                                    </span>
                                  ) : null}
                                  {share.neutral > 0 ? (
                                    <span
                                      data-segment="neutral"
                                      style={{ width: `${share.neutral}%`, background: COLORS.neutral, display: "flex", alignItems: "center", justifyContent: "center", minWidth: 0 }}
                                    >
                                      {share.neutral >= 10 ? <span style={{ fontSize: 9, fontWeight: 700, color: "#14101F", lineHeight: 1 }}>{share.neutral}%</span> : null}
                                    </span>
                                  ) : null}
                                  {share.negative > 0 ? (
                                    <span
                                      data-segment="negative"
                                      style={{ width: `${share.negative}%`, background: COLORS.negative, display: "flex", alignItems: "center", justifyContent: "center", minWidth: 0 }}
                                    >
                                      {share.negative >= 10 ? <span style={{ fontSize: 9, fontWeight: 700, color: "#14101F", lineHeight: 1 }}>{share.negative}%</span> : null}
                                    </span>
                                  ) : null}
                                </div>
                                <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[10px] tabular-nums text-[#6F6685]">
                                  <span className="inline-flex items-center gap-1">
                                    <span aria-hidden className="h-1.5 w-1.5 rounded-full" style={{ backgroundColor: COLORS.positive }} />
                                    {b.sentimentPositive} {topic.positive}
                                  </span>
                                  <span className="inline-flex items-center gap-1">
                                    <span aria-hidden className="h-1.5 w-1.5 rounded-full" style={{ backgroundColor: COLORS.neutral }} />
                                    {b.sentimentNeutral} {topic.neutral}
                                  </span>
                                  <span className="inline-flex items-center gap-1">
                                    <span aria-hidden className="h-1.5 w-1.5 rounded-full" style={{ backgroundColor: COLORS.negative }} />
                                    {b.sentimentNegative} {topic.negative}
                                  </span>
                                </div>
                              </div>
                            );
                          })}
                        </div>
                        {subject.topics.length > VISIBLE_TOPICS ? (
                          <button
                            type="button"
                            aria-expanded={isExpanded}
                            onClick={() =>
                              setExpanded((current) => ({ ...current, [subject.key]: !isExpanded }))
                            }
                            className={`mt-3 inline-flex min-h-9 items-center text-[10px] font-bold text-[#3D1D6E] underline underline-offset-2 ${FOCUS}`}
                          >
                            {isExpanded ? c.showFewerKeywords : c.showAllKeywords}
                          </button>
                        ) : null}
                      </>
                    )}
                  </article>
                );
              })}
            </div>
            </>
          )}
        </>
      ) : null}
    </>
  );

  if (embedded) return content;

  return (
    <section
      aria-labelledby={titleId}
      className="mt-4 rounded-[8px] border border-[var(--ui-line)] bg-white p-4 sm:p-5"
    >
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div className="max-w-3xl">
          <p className="text-[10px] font-bold uppercase tracking-[0.14em] text-[#B0338A]">
            {windowLabel || c.period}
          </p>
          <h2 id={titleId} className="mt-1 text-[18px] font-bold text-[#14101F]">
            {c.googleTopicsTitle}
          </h2>
          <p className="mt-1 text-[11px] leading-relaxed text-[#3B2D5E]">
            {c.googleTopicsDesc}
          </p>
        </div>
        {fetching && !loading ? (
          <span role="status" className="rounded-full bg-[#F4F2F7] px-2.5 py-1 text-[10px] font-semibold text-[#6F6685]">
            {c.refreshing}
          </span>
        ) : null}
      </header>
      {content}
    </section>
  );
}
