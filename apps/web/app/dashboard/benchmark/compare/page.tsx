"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useSearchParams, useRouter } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import LogoLoader from "@/components/LogoLoader";
import { apiFetch } from "@/lib/api-rag";
import {
  fetchComparison,
  fetchHistory,
  fetchReviewTopics,
  fetchReviews,
  fetchSavedPlaces,
  subjectKey,
  type SavedPlace,
  type SubjectReviews,
} from "@/lib/api-benchmark";
import ComparePicker, {
  MAX_COMPETITORS,
  type CompareSelection,
} from "@/components/benchmark/ComparePicker";
import LifetimeHero from "@/components/benchmark/LifetimeHero";
import PeriodTable from "@/components/benchmark/PeriodTable";
import StarDistributionBars from "@/components/benchmark/StarDistributionBars";
import TrendChart from "@/components/benchmark/TrendChart";

import SentimentMixChart from "@/components/benchmark/SentimentMixChart";
import GoogleTopicsSection from "@/components/benchmark/GoogleTopicsSection";
import FocusedKeywords from "@/components/analytics/FocusedKeywords";
import BenchmarkMap from "@/components/benchmark/BenchmarkMap";
import AiSummaryCard from "@/components/benchmark/AiSummaryCard";
import {
  defaultCompareMain,
  readLastCompareSelection,
  sanitizeCompareSelection,
  sortCompareChannels,
  writeLastCompareSelection,
  type CompareChannelOption,
  type StoredCompareSelection,
} from "@/lib/benchmark-selection";
import { useI18n } from "@/lib/i18n/I18nProvider";

const FOCUS =
  "focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-[#3D1D6E]";
const MAX_METHOD_NOTES = 12;

function readSelection(params: URLSearchParams): CompareSelection {
  const main = params.get("main");
  const vs = params.getAll("vs");
  if (main || vs.length) {
    return { main: main || null, competitors: vs.slice(0, MAX_COMPETITORS) };
  }
  const legacy = params.getAll("s");
  if (legacy.length) {
    return { main: legacy[0] ?? null, competitors: legacy.slice(1, MAX_COMPETITORS + 1) };
  }
  const left = params.get("left");
  const right = params.get("right");
  return { main: left || null, competitors: right ? [right] : [] };
}

/**
 * Two questions, two layers: lifetime standing first, then one admin-owned
 * review window. The page deliberately has no range selector and no duplicate
 * chart or table blocks; every number below the hero describes the same period
 * for every business.
 */
export default function ComparePage() {
  const { t, locale } = useI18n();
  const b = t.benchmark;
  const c = t.benchmark.compare;
  const router = useRouter();
  const params = useSearchParams();

  const savedQuery = useQuery({ queryKey: ["benchmark", "saved"], queryFn: fetchSavedPlaces });
  const saved: SavedPlace[] = savedQuery.data ?? [];

  const channelsQuery = useQuery({
    queryKey: ["benchmark", "own-locations-list"],
    queryFn: async () => {
      const data = await apiFetch("/api/v1/channels?limit=100");
      return sortCompareChannels(
        ((data.channels ?? []) as CompareChannelOption[]).filter(
          (channel) => channel.platform === "google_reviews" && channel.status === "active",
        ),
      );
    },
  });
  const own = channelsQuery.data ?? [];

  const selection = readSelection(params);
  const keys = [selection.main, ...selection.competitors].filter(
    (key): key is string => Boolean(key),
  );
  const [lastStored, setLastStored] = useState<StoredCompareSelection | null>(null);
  useEffect(() => {
    setLastStored(readLastCompareSelection());
  }, []);
  useEffect(() => {
    if (keys.length === 0) return;
    const stored = { main: selection.main, competitors: selection.competitors.slice(0, MAX_COMPETITORS) };
    writeLastCompareSelection(stored);
    setLastStored(stored);
  }, [selection.main, selection.competitors.join("|"), keys.length]);

  const compareQuery = useQuery({
    queryKey: ["benchmark", "compare", keys.join("|")],
    queryFn: () => fetchComparison(keys),
    enabled: keys.length > 0,
  });
  const subjects = compareQuery.data?.subjects ?? [];
  // The API returns an English label ("Last 90 days"); localize it from the
  // numeric window so Arabic shows "آخر 90 يوماً" instead of English.
  const windowDays = Number(compareQuery.data?.days ?? 0);
  const windowLabel = windowDays > 0
    ? (locale === "ar"
        ? (windowDays === 365
            ? "آخر 12 شهراً"
            : `آخر ${windowDays} يوماً`)
        : (compareQuery.data?.window_label ?? ""))
    : "";

  // History and reviews both resolve their window server-side when no `days`
  // is sent, so the UI never hardcodes 90 and cannot drift from admin config.
  const historyQuery = useQuery({
    queryKey: ["benchmark", "history", keys.join("|")],
    queryFn: () => fetchHistory(keys),
    enabled: keys.length > 0 && compareQuery.isSuccess,
  });

  const reviewsQuery = useQuery({
    queryKey: ["benchmark", "reviews", keys.join("|")],
    queryFn: () => fetchReviews(keys),
    enabled: keys.length > 0,
  });
  const reviewSubjects: SubjectReviews[] = reviewsQuery.data?.subjects ?? [];

  const reviewTopicsQuery = useQuery({
    queryKey: ["benchmark", "topics", keys.join("|")],
    queryFn: ({ signal }) => fetchReviewTopics(keys, signal),
    enabled: keys.length > 0,
    refetchInterval: (query) => {
      const data = query.state.data;
      if (!data) return false;
      const pending = data.subjects.some(
        (s) => s.kind === "saved" && s.status === "ready" && s.topics_ready === false,
      );
      return pending ? 15000 : false;
    },
  });
  const topicsReady =
    reviewTopicsQuery.isSuccess &&
    !reviewTopicsQuery.data.subjects.some(
      (s) => s.kind === "saved" && s.status === "ready" && s.topics_ready === false,
    );

  function update(next: CompareSelection) {
    const query = new URLSearchParams();
    if (next.main) query.set("main", next.main);
    next.competitors.forEach((key) => query.append("vs", key));
    const suffix = query.toString();
    router.replace(`/dashboard/benchmark/compare${suffix ? `?${suffix}` : ""}`, { scroll: false });
  }

  const benchSet = useMemo(
    () => saved.filter((place) => place.in_bench_set).slice(0, MAX_COMPETITORS),
    [saved],
  );
  // Truly bare URL only — a legacy ?s=/?left=/?right= link parses to a real
  // selection and must not be clobbered by the defaults.
  const bareUrl = !selection.main && selection.competitors.length === 0;
  const defaultsReady =
    (savedQuery.isSuccess || savedQuery.isError) &&
    (channelsQuery.isSuccess || channelsQuery.isError);
  const appliedDefaults = useRef(false);
  useEffect(() => {
    if (!bareUrl || !defaultsReady || appliedDefaults.current) return;
    appliedDefaults.current = true;
    const validKeys = new Set<string>([
      ...saved.map((place) => subjectKey("saved", place.place_id)),
      ...own.map((channel) => subjectKey("own", channel.id)),
    ]);
    const last = readLastCompareSelection();
    const restored = last ? sanitizeCompareSelection(last, validKeys) : null;
    if (restored && (restored.main || restored.competitors.length > 0)) {
      update({ main: restored.main, competitors: restored.competitors });
      return;
    }
    const main = defaultCompareMain(own);
    const competitors = benchSet
      .map((place) => subjectKey("saved", place.place_id))
      .filter((key) => key !== main)
      .slice(0, MAX_COMPETITORS);
    if (main || competitors.length > 0) {
      update({ main, competitors });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- runs once when data is ready
  }, [bareUrl, defaultsReady]);

  const canApplyLast = useMemo(() => {
    if (!lastStored) return false;
    const validKeys = new Set<string>([
      ...saved.map((place) => subjectKey("saved", place.place_id)),
      ...own.map((channel) => subjectKey("own", channel.id)),
    ]);
    const restored = sanitizeCompareSelection(lastStored, validKeys);
    if (!restored.main && restored.competitors.length === 0) return false;
    const sameMain = restored.main === selection.main;
    const sameComp =
      restored.competitors.length === selection.competitors.length &&
      restored.competitors.every((k, i) => k === selection.competitors[i]);
    return !(sameMain && sameComp);
  }, [lastStored, saved, own, selection.main, selection.competitors]);

  function applyLast() {
    if (!lastStored) return;
    const validKeys = new Set<string>([
      ...saved.map((place) => subjectKey("saved", place.place_id)),
      ...own.map((channel) => subjectKey("own", channel.id)),
    ]);
    const restored = sanitizeCompareSelection(lastStored, validKeys);
    if (restored.main || restored.competitors.length > 0) {
      update({ main: restored.main, competitors: restored.competitors });
    }
  }

  const methodNotes = useMemo(
    () => [...new Set(subjects.flatMap((subject) => subject.notes ?? []))].slice(0, MAX_METHOD_NOTES),
    [subjects],
  );

  return (
    <div className="team-ui h-full overflow-y-auto p-4 sm:p-6">
      <Link href="/dashboard/benchmark" className={`text-[12px] font-semibold text-[#3D1D6E] ${FOCUS}`}>
        ← {b.title}
      </Link>

      <header className="mt-4 rounded-[12px] bg-white p-5 shadow-[0_1px_3px_rgba(20,16,31,0.06),0_4px_12px_rgba(20,16,31,0.04)] sm:p-6">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="max-w-2xl">
            <p className="text-[11px] font-semibold uppercase tracking-[0.12em] text-[#B0338A]">
              {c.benchmarkCompare}
            </p>
            <h1 className="mt-1.5 text-balance text-[24px] font-bold leading-tight tracking-tight text-[#14101F] sm:text-[30px]">
              {c.fiveBusinessesTitle}
            </h1>
            <p className="mt-2 max-w-xl text-[13px] leading-relaxed text-[#5A5270]">
              {c.fiveBusinessesDesc}
            </p>
          </div>
          {windowLabel ? (
            <span className="shrink-0 inline-flex items-center rounded-full bg-[#F4F2F7] px-3 py-1.5 text-[11px] font-semibold text-[#3B2D5E]">
              {windowLabel}
            </span>
          ) : null}
        </div>
      </header>

      {(savedQuery.isError || channelsQuery.isError) ? (
        <div role="alert" className="mt-4 flex flex-wrap items-center gap-3 rounded-[8px] border border-[#FF4F6E]/35 bg-white px-3 py-2">
          <p className="text-[11px] font-semibold text-[#B3123A]">
            {savedQuery.isError && channelsQuery.isError
              ? c.couldNotLoadSavedBusinesses
              : savedQuery.isError
                ? c.couldNotLoadSavedBusinesses
                : c.couldNotLoadOwnLocations}
          </p>
          {savedQuery.isError ? (
            <button type="button" onClick={() => void savedQuery.refetch()} className={`inline-flex min-h-11 items-center rounded-[8px] border border-[#3D1D6E]/25 bg-white px-3 text-[10px] font-bold text-[#3D1D6E] ${FOCUS}`}>
              {t.common.retry}
            </button>
          ) : null}
          {channelsQuery.isError ? (
            <button type="button" onClick={() => void channelsQuery.refetch()} className={`inline-flex min-h-11 items-center rounded-[8px] border border-[#3D1D6E]/25 bg-white px-3 text-[10px] font-bold text-[#3D1D6E] ${FOCUS}`}>
              {t.common.retry}
            </button>
          ) : null}
        </div>
      ) : null}

      {channelsQuery.isSuccess && own.length > 0 && !own.some((channel) => channel.verified) ? (
        <div className="mt-4 rounded-[8px] border border-[#B0338A]/25 bg-white px-3 py-2">
          <p className="text-[11px] font-semibold text-[#3B2D5E]">
            {c.noVerifiedBranch}{" "}
            <Link href="/dashboard/verification" className={`underline ${FOCUS}`}>
              {c.verifyBranch}
            </Link>
          </p>
        </div>
      ) : null}

      <section className="mt-4 rounded-[8px] border border-[var(--ui-line)] bg-white p-3 sm:p-4">
        {canApplyLast ? (
          <div className="mb-3 flex justify-end">
            <button
              type="button"
              onClick={applyLast}
              className={`inline-flex min-h-11 items-center rounded-[8px] border border-[#3D1D6E]/25 bg-white px-3 text-[11px] font-bold text-[#3D1D6E] hover:bg-[#F4F2F7] ${FOCUS}`}
            >
              {c.useLastComparison}
            </button>
          </div>
        ) : null}
        <ComparePicker selection={selection} onChange={update} saved={saved} own={own} />
      </section>

      <div className="mt-4 flex items-start gap-2 rounded-[8px] border border-[#3D1D6E]/20 bg-[#F3EEFB] px-3 py-2 md:hidden">
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" aria-hidden="true" className="mt-0.5 shrink-0 text-[#3D1D6E]">
          <path d="M12 2 1 21h22L12 2zm1 14h-2v2h2v-2zm0-7h-2v5h2V9z" fill="currentColor" />
        </svg>
        <p className="text-[11px] leading-relaxed text-[#3D1D6E]">{c.desktopBest}</p>
      </div>

      {keys.length === 0 ? (
        <p className="mt-5 rounded-[8px] border border-dashed border-[var(--ui-line)] bg-white px-5 py-9 text-center text-[12px] text-[#3B2D5E]">
          {c.pickBusinessToBuild}
        </p>
      ) : compareQuery.isPending ? (
        <div className="mt-8 flex flex-col items-center justify-center gap-3 rounded-[8px] border border-[var(--ui-line)] bg-white px-5 py-14">
          <LogoLoader size={44} label={c.loadingComparison} showText />
          <p className="text-[11px] text-[#7C7392]">{c.pullingLatest}</p>
        </div>
      ) : compareQuery.isError ? (
        <div className="mt-5 rounded-[8px] border border-[#FF4F6E]/25 bg-white px-5 py-6">
          <p role="alert" className="text-[12px] font-semibold text-[#B32442]">{c.couldNotLoadComparison}</p>
          <button
            type="button"
            onClick={() => void compareQuery.refetch()}
            className={`mt-3 inline-flex min-h-11 items-center rounded-[8px] border border-[#3D1D6E]/25 bg-white px-3 text-[11px] font-bold text-[#3D1D6E] ${FOCUS}`}
          >
            {t.common.retry}
          </button>
        </div>
      ) : reviewTopicsQuery.isPending || !topicsReady ? (
        <div className="mt-8 flex flex-col items-center justify-center gap-3 rounded-[8px] border border-[var(--ui-line)] bg-white px-5 py-14">
          <LogoLoader size={44} label="Preparing benchmark data" showText />
          {(() => {
            const subjects = reviewTopicsQuery.data?.subjects ?? [];
            const pending = subjects.filter((s) => s.kind === "saved" && s.status === "ready" && s.topics_ready === false);
            const ready = subjects.length - pending.length;
            return subjects.length > 0 ? (
              <div className="flex flex-col items-center gap-2">
                <p className="text-[11px] font-semibold text-[#14101F]">
                  {ready}/{subjects.length} locations ready
                </p>
                <div className="h-1.5 w-40 overflow-hidden rounded-full bg-[#E9E3F3]" aria-hidden="true">
                  <div
                    className="h-full rounded-full bg-[#3D1D6E] transition-[width]"
                    style={{ width: `${(ready / subjects.length) * 100}%` }}
                  />
                </div>
              </div>
            ) : null;
          })()}
          <p className="text-[11px] text-[#7C7392]">
            Topic sentiment is being computed. Comparison cards will appear when ready.
          </p>
          {reviewTopicsQuery.isError ? (
            <button
              type="button"
              onClick={() => void reviewTopicsQuery.refetch()}
              className={`mt-2 inline-flex min-h-11 items-center rounded-[8px] border border-[#3D1D6E]/25 bg-white px-3 text-[11px] font-bold text-[#3D1D6E] ${FOCUS}`}
            >
              {t.common.retry}
            </button>
          ) : null}
        </div>
      ) : (
        <>
          <AiSummaryCard subjects={keys} />

          {/* Near the top on purpose: topic sentiment is the most actionable
              detail after the summary, so it should not sit under five
              aggregate cards at the bottom of the page. */}
          <GoogleTopicsSection
            subjects={subjects}
            mainKey={selection.main}
            topicsData={reviewTopicsQuery.data}
            topicsLoading={reviewTopicsQuery.isPending}
            topicsFetching={reviewTopicsQuery.isFetching}
            topicsError={reviewTopicsQuery.error}
            onRetryTopics={() => void reviewTopicsQuery.refetch()}
          />

          <LifetimeHero subjects={subjects} mainKey={selection.main} />

          <PeriodTable
            subjects={subjects}
            reviews={reviewSubjects}
            mainKey={selection.main}
            windowLabel={windowLabel}
            reviewsLoading={reviewsQuery.isPending}
          />

          <StarDistributionBars subjects={subjects} mainKey={selection.main} />

          <SentimentMixChart
            subjects={subjects}
            mainKey={selection.main}
            windowLabel={windowLabel}
          />

          <div className="mt-4">
            <FocusedKeywords />
          </div>

          <TrendChart
            history={historyQuery.data?.subjects ?? []}
            title={b.trendTitle}
            mainKey={selection.main}
            windowLabel={windowLabel}
            loading={historyQuery.isPending}
            error={historyQuery.error}
            onRetry={() => void historyQuery.refetch()}
          />

          {(() => {
            const mapPlaces = subjects
              .filter(
                (s) =>
                  s.available &&
                  typeof s.location?.latitude === "number" &&
                  Number.isFinite(s.location.latitude) &&
                  typeof s.location?.longitude === "number" &&
                  Number.isFinite(s.location.longitude),
              )
              .map((s) => ({
                id: s.key,
                place_id: s.id,
                name: s.name || s.id,
                address: s.address ?? null,
                rating: s.metrics.avg_rating,
                review_count: s.metrics.total_reviews,
                latitude: s.location!.latitude as number,
                longitude: s.location!.longitude as number,
                positive_pct: s.facts.positive_pct,
                negative_pct: s.facts.negative_pct,
                sentiment_ready:
                  s.facts.positive_pct != null || s.facts.negative_pct != null,
                is_main: s.key === selection.main,
              }));
            if (mapPlaces.length === 0) return null;
            return (
              <div className="mt-4">
                <BenchmarkMap variant="markers" places={mapPlaces} />
              </div>
            );
          })()}

          {methodNotes.length > 0 ? (
            <details className="mt-4 rounded-[8px] border border-[var(--ui-line)] bg-white px-4 py-3">
              <summary className={`cursor-pointer text-[11px] font-bold text-[#3D1D6E] ${FOCUS}`}>
                {c.methodology}
              </summary>
              <ul className="mt-2 space-y-1.5">
                {methodNotes.map((note) => (
                  <li key={note} className="text-[10px] leading-relaxed text-[#3B2D5E]">
                    {note}
                  </li>
                ))}
              </ul>
            </details>
          ) : null}
        </>
      )}
    </div>
  );
}
