"use client";

import { useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  addFocusedKeyword,
  fetchFocusedAvailableTopics,
  fetchFocusedKeywordInsights,
  fetchFocusedKeywords,
  fetchTopicLabels,
  removeFocusedKeyword,
  type FocusedKeywordInsight,
} from "@/lib/api-benchmark";
import { getEntitlements } from "@/lib/api-billing";
import { useI18n } from "@/lib/i18n/I18nProvider";
import { canAccess } from "@/lib/permissions";
import { queryKeys } from "@/lib/query-keys";
import { useTeamContext } from "@/lib/use-team-context";
import { topicLabelWithArabic } from "@/lib/topic-translations";

const FOCUS =
  "focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-[#3D1D6E]";

const MAX_FOCUSED = 10;

const SENTIMENT = {
  positive: "#8FC9A9",
  neutral: "#C7C2D0",
  negative: "#E2A1B2",
} as const;

const ZERO: FocusedKeywordInsight = {
  keyword: "",
  total: 0,
  positive: 0,
  neutral: 0,
  negative: 0,
  locations: 0,
};

function share(value: number, total: number): number {
  if (total <= 0) return 0;
  return Math.round((Math.max(0, value) / total) * 100);
}

function KeywordRow({
  keyword,
  insight,
  busy,
  loading,
  readOnly,
  onRemove,
  copy,
  locale,
  aiLabels,
}: {
  keyword: string;
  insight: FocusedKeywordInsight;
  busy: boolean;
  loading: boolean;
  readOnly: boolean;
  onRemove: () => void;
  copy: ReturnType<typeof useI18n>["t"]["analytics"]["focusedKeywords"];
  locale: string;
  aiLabels: Record<string, string>;
}) {
  const label = topicLabelWithArabic(keyword, locale, aiLabels);
  const total = Math.max(0, insight.total);
  const positivePct = share(insight.positive, total);
  const neutralPct = share(insight.neutral, total);
  const negativePct = Math.max(0, 100 - positivePct - neutralPct);

  return (
    <li>
      <div className="flex items-center justify-between gap-2">
        <span
          dir="auto"
          className="min-w-0 flex-1 truncate text-[12px] font-semibold text-[var(--ui-text)]"
          title={label}
        >
          {label}
        </span>
        {total > 0 ? (
          <span className="shrink-0 text-[10px] tabular-nums text-[var(--ui-ink-2)]">
            {insight.total} {copy.reviews} · {copy.locations(insight.locations)}
          </span>
        ) : null}
        {readOnly ? null : (
          <button
            type="button"
            onClick={onRemove}
            disabled={busy}
            aria-label={copy.remove.replace("{keyword}", keyword)}
            className={`inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-[6px] text-[14px] leading-none text-[var(--ui-ink-2)] transition hover:bg-[var(--ui-sunken)] hover:text-[var(--ui-text)] disabled:opacity-40 ${FOCUS}`}
          >
            ×
          </button>
        )}
      </div>

      {total > 0 ? (
        <>
          <div
            className="mt-1.5 flex h-2.5 overflow-hidden rounded-full bg-[var(--ui-sunken)]"
            role="img"
            aria-label={`${copy.positive} ${insight.positive}, ${copy.neutral} ${insight.neutral}, ${copy.negative} ${insight.negative}`}
          >
            <span
              className="h-full"
              style={{ width: `${positivePct}%`, backgroundColor: SENTIMENT.positive }}
            />
            <span
              className="h-full"
              style={{ width: `${neutralPct}%`, backgroundColor: SENTIMENT.neutral }}
            />
            <span
              className="h-full flex-1"
              style={{ backgroundColor: SENTIMENT.negative }}
            />
          </div>
          <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[10px] tabular-nums text-[var(--ui-ink-2)]">
            <span className="inline-flex items-center gap-1">
              <span
                aria-hidden
                className="h-1.5 w-1.5 rounded-full"
                style={{ backgroundColor: SENTIMENT.positive }}
              />
              {copy.positive} {insight.positive}
            </span>
            <span className="inline-flex items-center gap-1">
              <span
                aria-hidden
                className="h-1.5 w-1.5 rounded-full"
                style={{ backgroundColor: SENTIMENT.neutral }}
              />
              {copy.neutral} {insight.neutral}
            </span>
            <span className="inline-flex items-center gap-1">
              <span
                aria-hidden
                className="h-1.5 w-1.5 rounded-full"
                style={{ backgroundColor: SENTIMENT.negative }}
              />
              {copy.negative} {insight.negative}
            </span>
          </div>
        </>
      ) : loading ? (
        <div
          className="mt-1.5 h-2.5 animate-pulse rounded-full bg-[var(--ui-sunken)]"
          aria-hidden
        />
      ) : (
        <p className="mt-1 text-[10.5px] text-[var(--ui-ink-2)]">{copy.notScraped}</p>
      )}
    </li>
  );
}

export default function FocusedKeywords({ readOnly = false }: { readOnly?: boolean }) {
  const { t, locale } = useI18n();
  const copy = t.analytics.focusedKeywords;
  const queryClient = useQueryClient();
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // The API requires both the plan feature and the team permission. Gate the
  // request here so a locked/under-permissioned surface never fires a 403.
  const entitlementsQuery = useQuery({
    queryKey: queryKeys.billing.entitlements(),
    queryFn: getEntitlements,
  });
  const teamContextQuery = useTeamContext();
  const canUseFocusedKeywords =
    entitlementsQuery.data?.features?.benchmarking === true &&
    canAccess(teamContextQuery.data, "benchmark.view");

  const keywordsQuery = useQuery({
    queryKey: ["benchmark", "focused-keywords"],
    queryFn: fetchFocusedKeywords,
    enabled: canUseFocusedKeywords,
  });
  const keywords = keywordsQuery.data ?? [];

  const insightsQuery = useQuery({
    queryKey: ["benchmark", "focused-keywords", "insights"],
    queryFn: fetchFocusedKeywordInsights,
    enabled: canUseFocusedKeywords && keywordsQuery.isSuccess,
    // New syncs land in the background; refresh the radar without a reload.
    refetchInterval: 60_000,
  });

  const availableQuery = useQuery({
    queryKey: ["benchmark", "focused-keywords", "available"],
    queryFn: fetchFocusedAvailableTopics,
    enabled: canUseFocusedKeywords && keywordsQuery.isSuccess,
    refetchInterval: 60_000,
  });

  const insightByKeyword = useMemo(
    () => new Map((insightsQuery.data ?? []).map((item) => [item.keyword, item])),
    [insightsQuery.data],
  );

  const tracked = useMemo(
    () => new Set(keywords.map((item) => item.keyword.toLocaleLowerCase())),
    [keywords],
  );

  const isArabic = locale.toLowerCase().startsWith("ar");
  const labelsQuery = useQuery({
    queryKey: ["benchmark", "topic-labels", keywords.map((k) => k.keyword).join("|")],
    queryFn: () => fetchTopicLabels(keywords.map((k) => k.keyword)),
    enabled: canUseFocusedKeywords && isArabic && keywords.length > 0,
    staleTime: 30 * 24 * 60 * 60 * 1000,
    retry: false,
  });
  const aiLabels = labelsQuery.data ?? {};

  const suggestions = useMemo(() => {
    const needle = value.trim().toLocaleLowerCase();
    return (availableQuery.data ?? [])
      .filter((item) => !tracked.has(item.keyword.toLocaleLowerCase()))
      .filter(
        (item) => !needle || item.keyword.toLocaleLowerCase().includes(needle),
      )
      .slice(0, 8);
  }, [availableQuery.data, tracked, value]);

  const full = keywords.length >= MAX_FOCUSED;

  async function invalidate() {
    await queryClient.invalidateQueries({
      queryKey: ["benchmark", "focused-keywords"],
    });
  }

  async function add(keyword: string) {
    const next = keyword.trim();
    if (next.length < 2 || busy || full) return;
    setBusy("add");
    setError(null);
    try {
      await addFocusedKeyword(next);
      setValue("");
      await invalidate();
    } catch (e) {
      setError(e instanceof Error ? e.message : copy.addFailed);
    } finally {
      setBusy(null);
    }
  }

  async function remove(item: { id: string; keyword: string }) {
    if (busy) return;
    setBusy(item.id);
    setError(null);
    try {
      await removeFocusedKeyword(item.id);
      await invalidate();
    } catch (e) {
      setError(e instanceof Error ? e.message : copy.removeFailed);
    } finally {
      setBusy(null);
    }
  }

  if (!canUseFocusedKeywords) {
    return null;
  }

  if (keywordsQuery.isPending) {
    return (
      <section aria-label={copy.title} className="ui-card p-5">
        <p className="text-[12px] text-[var(--ui-ink-2)]">{copy.loading}</p>
        <div className="mt-4 space-y-3" aria-hidden>
          {[0, 1, 2].map((i) => (
            <div
              key={i}
              className="h-8 animate-pulse rounded-[8px] bg-[var(--ui-sunken)]"
              style={{ width: `${90 - i * 12}%` }}
            />
          ))}
        </div>
      </section>
    );
  }

  if (keywordsQuery.isError) {
    return (
      <section aria-label={copy.title} className="ui-card p-5">
        <p role="alert" className="text-[12px] font-semibold text-[#B3123A]">
          {copy.loadFailed}
        </p>
        <button
          type="button"
          onClick={() => void keywordsQuery.refetch()}
          className={`mt-3 inline-flex min-h-11 items-center rounded-[8px] border border-[var(--ui-line)] bg-white px-3 text-[11px] font-bold text-[var(--ui-text)] ${FOCUS}`}
        >
          {copy.retry}
        </button>
      </section>
    );
  }

  return (
    <section aria-labelledby="focused-keywords-title" className="ui-card p-5">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <h2
            id="focused-keywords-title"
            className="text-[14px] font-bold text-[var(--ui-text)]"
          >
            {copy.title}
          </h2>
          <p className="mt-0.5 max-w-2xl text-[11px] leading-relaxed text-[var(--ui-ink-2)]">
            {copy.subtitle}
          </p>
        </div>
        <span className="shrink-0 rounded-full bg-[var(--ui-sunken)] px-2.5 py-1 text-[10px] font-bold tabular-nums text-[var(--ui-ink-2)]">
          {copy.limit
            .replace("{count}", String(keywords.length))
            .replace("{max}", String(MAX_FOCUSED))}
        </span>
      </div>

      {readOnly ? null : (
        <>
          <form
            className="mt-4"
            onSubmit={(event) => {
              event.preventDefault();
              void add(value);
            }}
          >
            <label
              htmlFor="focused-keyword-input"
              className="text-[11px] font-semibold text-[var(--ui-text)]"
            >
              {copy.inputLabel}
            </label>
            <div className="mt-1.5 flex items-center gap-2">
              <input
                id="focused-keyword-input"
                value={value}
                onChange={(event) => setValue(event.target.value)}
                placeholder={copy.placeholder}
                dir="auto"
                autoComplete="off"
                disabled={full || busy !== null}
                className={`ui-input h-10 min-w-0 flex-1 rounded-[8px] bg-white px-3 text-[12px] text-[var(--ui-text)] ${FOCUS}`}
              />
              <button
                type="submit"
                disabled={full || busy !== null || value.trim().length < 2}
                aria-busy={busy === "add"}
                className={`inline-flex h-10 shrink-0 items-center rounded-[8px] bg-[var(--ui-ink)] px-4 text-[12px] font-semibold text-[var(--ui-on-ink)] disabled:opacity-40 ${FOCUS}`}
              >
                {copy.add}
              </button>
            </div>
            {full ? (
              <p className="mt-1.5 text-[10.5px] text-[var(--ui-ink-2)]">
                {copy.full.replace("{max}", String(MAX_FOCUSED))}
              </p>
            ) : null}
          </form>

          {suggestions.length > 0 ? (
            <div className="mt-3 flex flex-wrap items-center gap-1.5">
              <span className="text-[10px] font-semibold uppercase tracking-wide text-[var(--ui-ink-2)]">
                {copy.suggestions}
              </span>
              {suggestions.map((item) => (
                <button
                  key={item.keyword}
                  type="button"
                  onClick={() => void add(item.keyword)}
                  disabled={busy !== null || full}
                  className={`rounded-full bg-[var(--ui-sunken)] px-2.5 py-1 text-[10.5px] font-semibold text-[var(--ui-text)] transition hover:brightness-95 disabled:opacity-40 ${FOCUS}`}
                >
                  {item.keyword}
                </button>
              ))}
            </div>
          ) : null}

          {availableQuery.isSuccess && suggestions.length === 0 && keywords.length === 0 ? (
            <p className="mt-3 text-[10.5px] text-[var(--ui-ink-2)]">
              {copy.suggestionsEmpty}
            </p>
          ) : null}
        </>
      )}

      {error ? (
        <p role="alert" className="mt-3 text-[11px] font-semibold text-[#B3123A]">
          {error}
        </p>
      ) : null}

      {keywords.length === 0 ? (
        <div className="mt-5 rounded-[8px] bg-[var(--ui-sunken)] px-4 py-6 text-center">
          <p className="text-[12px] font-semibold text-[var(--ui-text)]">
            {copy.emptyTitle}
          </p>
          <p className="mx-auto mt-1 max-w-sm text-[11px] leading-relaxed text-[var(--ui-ink-2)]">
            {copy.emptyDesc}
          </p>
        </div>
      ) : (
        <ul className="mt-4 space-y-4">
          {keywords.map((item) => (
            <KeywordRow
              key={item.id}
              keyword={item.keyword}
              insight={insightByKeyword.get(item.keyword) ?? { ...ZERO, keyword: item.keyword }}
              busy={busy === item.id}
              loading={insightsQuery.isPending}
              readOnly={readOnly}
              onRemove={() => void remove(item)}
              copy={copy}
              locale={locale}
              aiLabels={aiLabels}
            />
          ))}
        </ul>
      )}
    </section>
  );
}


