"use client";

import { useCallback, useRef, useState } from "react";
import { useI18n } from "@/lib/i18n/I18nProvider";
import Link from "next/link";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import HeatmapGrid from "@/components/benchmark/HeatmapGrid";
import OwnLocations from "@/components/benchmark/OwnLocations";
import FocusedKeywords from "@/components/analytics/FocusedKeywords";
import NewFeatureBanner from "@/components/dashboard/NewFeatureBanner";
import {
  deleteBenchmarkPlace,
  fetchSavedPlaces,
  isSavedPlaceBenchmarkReady,
  isSavedPlaceReady,
  refreshBenchmarkPlace,
  saveBenchmarkPlace,
  savedPlaceStage,
  searchPlaces,
  setBenchmarkHeatmap,
  type BenchmarkSearchResponse,
  type PlaceResult,
  type SavedPlace,
} from "@/lib/api-benchmark";
const FOCUS = "focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-[var(--ui-ink)]";

export default function BenchmarkPage() {
  const { t } = useI18n();
  const b = t.benchmark;
  const queryClient = useQueryClient();
  const [query, setQuery] = useState("");
  const [searchRes, setSearchRes] = useState<BenchmarkSearchResponse | null>(null);
  const [searching, setSearching] = useState(false);
  const [searched, setSearched] = useState(false);
  // Distinguish "the search failed / timed out" from "genuinely no matches".
  // Showing "No businesses found" for a timeout hides the real problem.
  const [searchError, setSearchError] = useState<string | null>(null);
  // Per-place busy set: two cards can sync at the same time without the first
  // one's spinner disappearing when the second starts.
  const [busyIds, setBusyIds] = useState<string[]>([]);
  const [savingIds, setSavingIds] = useState<string[]>([]);
  const [menuId, setMenuId] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [showAllSaved, setShowAllSaved] = useState(false);

  const savedQuery = useQuery({
    queryKey: ["benchmark", "saved"],
    queryFn: fetchSavedPlaces,
    // Fast poll while the worker catches up. Once every place is ready, keep a
    // slow poll so a fetch shared by another tenant still moves the "last
    // synced" timestamps without a manual refresh.
    refetchInterval: (query) => {
      const data = query.state.data;
      return data?.some((place) => !isSavedPlaceBenchmarkReady(place)) ? 15_000 : 60_000;
    },
  });
  const saved = savedQuery.data ?? [];
  const benchReadyCount = saved.filter(isSavedPlaceBenchmarkReady).length;
  const pendingCount = saved.length - benchReadyCount;
  const failedCount = saved.filter((place) => savedPlaceStage(place) === "failed").length;
  const workingCount = Math.max(0, pendingCount - failedCount);
  const SAVED_PREVIEW = 6;
  const visibleSaved = showAllSaved ? saved : saved.slice(0, SAVED_PREVIEW);
  const hasMoreSaved = saved.length > SAVED_PREVIEW;

  // Search is explicit (button/Enter), never search-as-you-type. The ref guards
  // against a second submit while one is in flight — the disabled button covers
  // the UI, this covers programmatic/rapid Enter presses and stale closures.
  const searchingRef = useRef(false);

  function reportActionError(error: unknown) {
    setActionError(error instanceof Error ? error.message : b.actionFailed);
  }

  async function resyncSavedPlaces() {
    try {
      await queryClient.invalidateQueries({ queryKey: ["benchmark", "saved"] });
    } catch (error) {
      console.error("Could not refresh saved benchmark places", error);
      reportActionError(error);
    }
  }

  async function retrySavedPlaces() {
    setActionError(null);
    await resyncSavedPlaces();
  }

  const search = useCallback(async () => {
    const q = query.trim();
    if (q.length < 2 || searchingRef.current) return;
    searchingRef.current = true;
    setSearching(true);
    setSearched(true);
    setSearchError(null);
    try {
      setSearchRes(await searchPlaces(q));
    } catch (e) {
      // A failed/timed-out search is NOT "no matches" — say so, and keep any
      // previous results visible so the tenant isn't left with a blank page.
      setSearchError(e instanceof Error ? e.message : b.searchFailed);
    } finally {
      searchingRef.current = false;
      setSearching(false);
    }
  }, [query, b.searchFailed]);

  async function save(place: PlaceResult) {
    setSavingIds((ids) => (ids.includes(place.place_id) ? ids : [...ids, place.place_id]));
    setActionError(null);
    let saved = false;
    try {
      await saveBenchmarkPlace({
        place_id: place.place_id,
        label: place.name,
        latitude: place.latitude,
        longitude: place.longitude,
        rating: place.rating,
        review_count: place.review_count,
        // The Maps URL carries the feature id the free detail/review endpoints
        // use; the photo makes the saved card recognizable immediately.
        maps_url: place.maps_url,
        thumbnail: place.thumbnail,
      });
      saved = true;
      await queryClient.invalidateQueries({ queryKey: ["benchmark", "saved"] });
      setSearchRes((prev) => prev ? {
        ...prev,
        nearby: prev.nearby.filter((p) => p.place_id !== place.place_id),
        other: prev.other.filter((p) => p.place_id !== place.place_id),
      } : prev);
    } catch (error) {
      // Keep the result visible so the tenant can retry; saved card may be not ready.
      reportActionError(error);
      await resyncSavedPlaces();
    } finally {
      setSavingIds((ids) => ids.filter((id) => id !== place.place_id));
    }
    if (saved) {
      // Fetch details in the background so the save button is free for the next
      // business immediately; the card shows its own readiness stage meanwhile.
      void refreshBenchmarkPlace(place.place_id)
        .catch((error) => reportActionError(error))
        .finally(() => {
          void resyncSavedPlaces();
        });
    }
  }

  function markBusy(id: string) {
    setBusyIds((ids) => (ids.includes(id) ? ids : [...ids, id]));
  }

  function clearBusy(id: string) {
    setBusyIds((ids) => ids.filter((item) => item !== id));
  }

  async function toggleHeatmap(place: SavedPlace) {
    markBusy(place.place_id);
    setActionError(null);
    try {
      await setBenchmarkHeatmap(place.place_id, !place.in_heatmap);
      await queryClient.invalidateQueries({ queryKey: ["benchmark", "saved"] });
    } catch (error) {
      reportActionError(error);
      await resyncSavedPlaces();
    } finally {
      clearBusy(place.place_id);
    }
  }

  async function remove(placeId: string) {
    markBusy(placeId);
    setActionError(null);
    try {
      await deleteBenchmarkPlace(placeId);
      await queryClient.invalidateQueries({ queryKey: ["benchmark", "saved"] });
    } catch (error) {
      reportActionError(error);
      await resyncSavedPlaces();
    } finally {
      clearBusy(placeId);
    }
  }

  async function refresh(place: SavedPlace) {
    markBusy(place.place_id);
    setActionError(null);
    try {
      await refreshBenchmarkPlace(place.place_id);
    } catch (error) {
      reportActionError(error);
    } finally {
      await resyncSavedPlaces();
      clearBusy(place.place_id);
    }
  }

  return (
    <div className="team-ui h-full overflow-y-auto p-4 sm:p-6">
      <NewFeatureBanner
        id="focused-keywords-v1"
        title={b.newFeature.title}
        body={b.newFeature.body}
        href="/dashboard/benchmark/compare"
        linkLabel={b.newFeature.cta}
        className="mb-5"
      />

      {/* 1 — Hero: compact search-first entry point */}
      <section className="relative mb-5 overflow-hidden rounded-[12px] bg-white px-5 py-6 shadow-[0_1px_3px_rgba(20,16,31,0.06),0_4px_12px_rgba(20,16,31,0.04)] sm:px-7 sm:py-7">
        <span aria-hidden className="pointer-events-none absolute -right-6 -top-6 h-24 w-24 rounded-full bg-[#FF4F6E]/6" />
        <span aria-hidden className="pointer-events-none absolute right-12 top-8 h-3 w-3 rounded-full bg-[#FF4F6E]/40" />

        <div className="relative mx-auto max-w-3xl">
          <h1 className="text-[24px] font-bold tracking-tight text-[#14101F] sm:text-[30px]">
            {b.title}
          </h1>
          <p className="mt-1.5 max-w-xl text-[13px] leading-relaxed text-[#5A5270]">
            {b.subtitle}
          </p>

          <div className="mt-5 flex w-full max-w-3xl items-center gap-3">
          <div className="flex min-w-0 flex-1 items-center gap-3 rounded-[8px] border border-[var(--ui-line)] bg-white px-4 py-3 shadow-[0_1px_2px_rgba(20,16,31,0.06)]">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" className="h-4 w-4 shrink-0 text-[#3B2D5E]" aria-hidden>
              <circle cx="11" cy="11" r="7" />
              <path d="M20 20l-3.5-3.5" strokeLinecap="round" />
            </svg>
            <input
              id="benchmark-search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  void search();
                }
              }}
              placeholder={b.searchPlaceholder}
              aria-label={b.searchAria}
              className={`min-w-0 flex-1 bg-transparent text-[13px] text-[#14101F] outline-none placeholder:text-[#3B2D5E]/70 ${FOCUS}`}
            />
            {/* Explicit submit: never search-as-you-type. The button stays
                disabled for the whole request. */}
            <button
              type="button"
              onClick={() => void search()}
              disabled={searching || query.trim().length < 2}
              aria-label={b.searchAria}
              className={`flex shrink-0 items-center justify-center gap-1.5 rounded-[8px] bg-[#3D1D6E] px-4 py-1.5 text-[12px] font-bold text-white disabled:opacity-50 ${FOCUS}`}
            >
              {searching ? (
                <svg viewBox="0 0 24 24" fill="none" className="h-3.5 w-3.5 animate-spin" aria-hidden>
                  <circle cx="12" cy="12" r="9" stroke="currentColor" strokeWidth="3" className="opacity-25" />
                  <path d="M21 12a9 9 0 0 0-9-9" stroke="currentColor" strokeWidth="3" strokeLinecap="round" />
                </svg>
              ) : null}
              <span className="min-w-[52px] text-center">{searching ? b.searching : b.searchButton}</span>
            </button>
          </div>
            <Link
              href="/dashboard/benchmark/compare"
              className={`shrink-0 inline-flex h-[46px] items-center gap-2 rounded-[8px] bg-[#3D1D6E] px-5 text-[12px] font-semibold text-white shadow-[0_1px_2px_rgba(61,29,110,0.25)] transition-colors hover:bg-[#4A2A80] active:translate-y-[1px] ${FOCUS}`}
            >
              <svg viewBox="0 0 16 16" fill="none" className="h-4 w-4" aria-hidden>
                <path d="M3 2v12M13 2v12M5 5h6M5 8h4M5 11h6" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
              </svg>
              {b.compareAction ?? "Compare"}
            </Link>
          </div>
          {searching ? (
            <p className="mt-2 text-[11px] text-[#3B2D5E]">{b.searchSlowHint}</p>
          ) : searchError ? (
            <p role="alert" className="mt-2 text-[11px] text-red-600">{searchError}</p>
          ) : searched && (searchRes?.nearby.length ?? 0) === 0 && (searchRes?.other.length ?? 0) === 0 && query.length >= 2 ? (
            <p className="mt-2 text-[11px] text-[#3B2D5E]">{b.noBusinessesFound}</p>
          ) : null}
          {(searchRes?.nearby.length || searchRes?.other.length) ? (
            <div className="mt-3 max-h-80 overflow-y-auto rounded-[8px] border border-[var(--ui-line)] bg-white text-left">
              {searchRes?.nearby.length ? (
                <div>
                  <p className="px-4 pt-3 pb-1 text-[10px] font-bold uppercase tracking-wide text-[#3D1D6E]">
                    {b.nearby}{searchRes.location?.city ? ` · ${searchRes.location.city}` : searchRes.location?.country ? ` · ${searchRes.location.country}` : ""}
                  </p>
                  <ul>
                    {searchRes.nearby.map((place) => (
                      <li key={place.place_id} className="flex items-center gap-3 border-b border-[var(--ui-line)] px-4 py-2.5 last:border-b-0">
                        <div className="min-w-0 flex-1">
                          <p className="truncate text-[12px] font-semibold text-[#14101F]">{place.name || b.unnamedPlace}</p>
                          <p className="truncate text-[11px] text-[#3B2D5E]">{place.address}</p>
                          <p className="mt-0.5 text-[10px] text-[#3B2D5E]/80">{place.rating != null ? `${place.rating.toFixed(1)}★` : "—"} · {place.review_count ?? "—"} {b.reviews}</p>
                        </div>
                        {savingIds.includes(place.place_id) ? (
                          <div className="w-32 shrink-0">
                            <p className="text-[10px] font-semibold text-[#3D1D6E]">{b.fetchingDetails}</p>
                            <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-[#E9E3F3]"><div className="h-full w-2/3 animate-pulse rounded-full bg-[#3D1D6E]" /></div>
                          </div>
                        ) : (
                          <button type="button" onClick={() => void save(place)} disabled={savingIds.length > 0} className={`shrink-0 rounded-[8px] bg-[#3D1D6E] px-3 py-1.5 text-[11px] font-bold text-white disabled:opacity-50 ${FOCUS}`}>{b.save}</button>
                        )}
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}
              {searchRes?.nearby.length && searchRes?.other.length ? (
                <div className="flex items-center gap-3 px-4 py-2">
                  <div className="h-px flex-1 bg-[var(--ui-line)]" />
                  <span className="text-[10px] font-bold uppercase tracking-wide text-[#5A5270]">
                    {b.otherLocations}{searchRes.location?.country ? ` · ${searchRes.location.country}` : ""}
                  </span>
                  <div className="h-px flex-1 bg-[var(--ui-line)]" />
                </div>
              ) : null}
              {searchRes?.other.length ? (
                <ul>
                  {searchRes.other.map((place) => (
                    <li key={place.place_id} className="flex items-center gap-3 border-b border-[var(--ui-line)] px-4 py-2.5 last:border-b-0">
                      <div className="min-w-0 flex-1">
                        <p className="truncate text-[12px] font-semibold text-[#14101F]">{place.name || b.unnamedPlace}</p>
                        <p className="truncate text-[11px] text-[#3B2D5E]">{place.address}</p>
                        <p className="mt-0.5 text-[10px] text-[#3B2D5E]/80">{place.rating != null ? `${place.rating.toFixed(1)}★` : "—"} · {place.review_count ?? "—"} {b.reviews}</p>
                      </div>
                      {savingIds.includes(place.place_id) ? (
                        <div className="w-32 shrink-0">
                          <p className="text-[10px] font-semibold text-[#3D1D6E]">{b.fetchingDetails}</p>
                          <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-[#E9E3F3]"><div className="h-full w-2/3 animate-pulse rounded-full bg-[#3D1D6E]" /></div>
                        </div>
                      ) : (
                        <button type="button" onClick={() => void save(place)} className={`shrink-0 rounded-[8px] bg-[#3D1D6E] px-3 py-1.5 text-[11px] font-bold text-white ${FOCUS}`}>{b.save}</button>
                      )}
                    </li>
                  ))}
                </ul>
              ) : null}
            </div>
          ) : null}
          <p className="mt-2 text-[10px] text-[#3B2D5E]">{b.dataFromGoogleMaps}</p>
        </div>
      </section>

      {/* 2 — Focused keywords: read-only radar; keyword edits live on Compare */}
      <section className="mb-6">
        <FocusedKeywords readOnly />
      </section>

      {/* 3 — Heatmap: a grid of colour-coded cards; click for a snapshot modal */}
      <section className="mb-6">
        <HeatmapGrid />
      </section>

      {/* 4 — Saved business cards */}
      <section aria-label={b.savedBusinesses.replace("{n}", String(saved.length))}>
        <h2 className="mb-1 text-[14px] font-bold text-[var(--ui-text)]">
          {b.savedBusinesses.replace("{n}", String(saved.length))}
        </h2>

        {saved.length > 0 ? (
          <div className="mb-3 flex flex-wrap items-center gap-2 text-[11px] text-[#3B2D5E]">
            <span className="font-semibold text-[#14101F]">
              {b.benchmarkReadyCount
                .replace("{ready}", String(benchReadyCount))
                .replace("{total}", String(saved.length))}
            </span>
            <div className="h-1.5 w-32 overflow-hidden rounded-full bg-[#E9E3F3]" aria-hidden="true">
              <div
                className="h-full rounded-full bg-[#3D1D6E] transition-[width]"
                style={{ width: `${saved.length > 0 ? (benchReadyCount / saved.length) * 100 : 0}%` }}
              />
            </div>
            {workingCount > 0 ? (
              <span
                className="inline-flex items-center gap-1.5 rounded-full bg-[#EDE6F7] px-2 py-0.5 font-semibold text-[#3D1D6E]"
                title={b.checkingProgress}
              >
                <span aria-hidden className="h-1.5 w-1.5 animate-pulse rounded-full bg-[#3D1D6E]" />
                {b.inProgress.replace("{count}", String(workingCount))}
              </span>
            ) : null}
            {failedCount > 0 ? (
              <span className="inline-flex items-center gap-1.5 rounded-full bg-[#FDEDEB] px-2 py-0.5 font-semibold text-[#B42318]">
                {b.needsRetry.replace("{count}", String(failedCount))}
              </span>
            ) : null}
          </div>
        ) : null}
        {actionError ? (
          <div role="alert" className="mb-3 flex flex-wrap items-center justify-between gap-3 rounded-[8px] border border-[#FF4F6E]/35 bg-white px-3 py-2">
            <p className="text-[12px] font-semibold text-[#B42318]">{actionError}</p>
            <button
              type="button"
              onClick={() => void retrySavedPlaces()}
              className={`inline-flex min-h-11 items-center rounded-[8px] border border-[#3D1D6E]/25 bg-white px-3 text-[11px] font-bold text-[#3D1D6E] ${FOCUS}`}
            >
              {t.common.retry}
            </button>
          </div>
        ) : null}
        {savedQuery.isPending ? (
          <p className="text-[12px] text-[var(--ui-ink-2)]">{b.loading}</p>
        ) : savedQuery.isError ? (
          <div className="rounded-[8px] border border-[#FF4F6E]/25 bg-white px-5 py-6">
            <p role="alert" className="text-[12px] font-semibold text-[#B42318]">{b.loadFailed}</p>
            <button
              type="button"
              onClick={() => void savedQuery.refetch()}
              className={`mt-3 rounded-[8px] border border-[#3D1D6E]/25 bg-white px-3 py-1.5 text-[11px] font-bold text-[#3D1D6E] ${FOCUS}`}
            >
              {t.common.retry}
            </button>
          </div>
        ) : saved.length === 0 ? (
          <p className="rounded-[8px] border border-dashed border-[var(--ui-line)] bg-white px-5 py-8 text-center text-[12px] text-[var(--ui-ink-2)]">
            {b.nothingSaved}
          </p>
        ) : (
          <>
          {/* Explicit one column on phones: an implicit `auto` track sizes to
              the card's max-content (a nowrap address line), which made the
              whole page 573px wide on a 390px screen. */}
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            {visibleSaved.map((place) => {
              const detailsReady = isSavedPlaceReady(place);
              const benchReady = isSavedPlaceBenchmarkReady(place);
              const fetching = busyIds.includes(place.place_id);
              const stage = savedPlaceStage(place);
              const name = place.label || place.name || b.savedBusiness;
              // Two-letter monogram keeps the avatar legible even for long business names.
              const initials = name.split(/\s+/).filter(Boolean).slice(0, 2).map((word) => word[0]).join("").toUpperCase() || "?";
              const reviewCount = place.review_count != null ? place.review_count.toLocaleString("en-US") : "—";
              const isWorking = fetching || stage === "details" || stage === "sentiment";
              const statusLabel = fetching
                ? b.syncing
                : stage === "ready"
                  ? b.readyForBenchmarking
                  : stage === "failed"
                    ? b.syncFailed
                    : stage === "details"
                      ? b.fetchingDetails
                      : stage === "sentiment"
                        ? b.computingSentiment
                        : b.notReadyForBenchmarking;
              const statusClass = fetching
                ? "bg-[#EDE6F7] text-[#3D1D6E]"
                : stage === "ready"
                  ? "bg-[#E8F4EE] text-[#0B6B47]"
                  : stage === "failed"
                    ? "bg-[#FDEDEB] text-[#B42318]"
                    : stage === "details" || stage === "sentiment"
                      ? "bg-[#EDE6F7] text-[#3D1D6E]"
                      : "bg-white text-[#5A5270]";
              const statusDot = fetching
                ? "bg-[#3D1D6E]"
                : stage === "ready"
                  ? "bg-[#0F7A52]"
                  : stage === "failed"
                    ? "bg-[#B42318]"
                    : stage === "details" || stage === "sentiment"
                      ? "bg-[#3D1D6E]"
                      : "bg-[#9C94AE]";
              const stageStep = stage === "ready" ? 3 : stage === "sentiment" ? 3 : stage === "details" ? 1 : 0;
              const stageSegments: Array<"done" | "active" | "empty"> = stage === "ready"
                ? ["done", "done", "done"]
                : stage === "sentiment"
                  ? ["done", "done", "active"]
                  : stage === "details"
                    ? ["active", "empty", "empty"]
                    : ["empty", "empty", "empty"];
              // `fetched_at` is the shared-cache fetch time fanned out to every
              // tenant row, so it also moves when another tenant synced first.
              const fetchedMs = place.fetched_at ? new Date(place.fetched_at).getTime() : null;
              const ageMinutes = fetchedMs != null && Number.isFinite(fetchedMs)
                ? Math.max(0, Math.floor((Date.now() - fetchedMs) / 60_000))
                : null;
              const syncAgo = ageMinutes == null
                ? b.neverSynced
                : ageMinutes < 1
                  ? b.syncedJustNow
                  : ageMinutes < 60
                    ? b.syncedMinutesAgo(ageMinutes)
                    : ageMinutes < 1440
                      ? b.syncedHoursAgo(Math.floor(ageMinutes / 60))
                      : b.syncedDaysAgo(Math.floor(ageMinutes / 1440));
              return (
              <article key={place.id} className="group relative flex h-full flex-col rounded-[12px] bg-white p-5 shadow-[0_1px_2px_rgba(20,16,31,0.04)] transition-shadow hover:shadow-[0_4px_12px_rgba(20,16,31,0.08)]">
                <div className="flex items-start gap-3">
                  {/* Google-sourced logo: photo when available, monogram otherwise. */}
                  <div className="relative shrink-0">
                    <div className="flex h-[50px] w-[50px] items-center justify-center overflow-hidden rounded-[12px] bg-[#F8F6FB]">
                      {place.thumbnail ? (
                        <img
                          src={place.thumbnail}
                          alt=""
                          loading="lazy"
                          referrerPolicy="no-referrer"
                          className="h-full w-full object-cover"
                        />
                      ) : (
                        <span aria-hidden className="text-[16px] font-bold text-[#3D1D6E]">{initials}</span>
                      )}
                    </div>
                    {/* Official Google G — four solid colours, no gradient. */}
                    <span aria-hidden className="absolute -bottom-1 -right-1 flex h-5 w-5 items-center justify-center rounded-full border border-[var(--ui-line)] bg-white shadow-[0_1px_3px_rgba(20,16,31,0.15)]">
                      <svg viewBox="0 0 48 48" className="h-3 w-3">
                        <path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z" />
                        <path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z" />
                        <path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z" />
                        <path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z" />
                      </svg>
                    </span>
                  </div>
                  <div className="min-w-0 flex-1">
                    {benchReady ? (
                      <Link
                        href={`/dashboard/benchmark/compare?vs=${encodeURIComponent(`saved:${place.place_id}`)}`}
                        className={`block truncate text-[13px] font-bold text-[#14101F] transition hover:text-[#3D1D6E] active:translate-y-[2px] active:scale-[0.98] ${FOCUS}`}
                      >
                        {name}
                      </Link>
                    ) : (
                      <p className="truncate text-[13px] font-bold text-[#14101F]">{name}</p>
                    )}
                    {place.address ? (
                      <p className="mt-0.5 truncate text-[11px] text-[#3B2D5E]" title={place.address}>{place.address}</p>
                    ) : null}
                    <div className="mt-3 flex items-center gap-1.5">
                      <span className="font-display text-[20px] font-bold leading-none text-[#14101F]">
                        {place.rating != null ? place.rating.toFixed(1) : "—"}
                      </span>
                      <span className="text-[14px] text-[#F5A623]">★</span>
                      <span className="text-[11px] text-[#5A5270]">{reviewCount} {b.reviews}</span>
                    </div>
                    <div className="mt-2" aria-live="polite">
                      <span
                        className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[10px] font-semibold ${statusClass}`}
                        title={stage === "failed" && place.last_scrape_error ? place.last_scrape_error : undefined}
                      >
                        <span aria-hidden className={`h-1.5 w-1.5 rounded-full ${statusDot} ${isWorking ? "animate-pulse" : ""}`} />
                        {statusLabel}
                      </span>
                      {stage === "details" || stage === "sentiment" ? (
                        <div className="mt-1.5 flex items-center gap-2">
                          <div className="flex flex-1 gap-1" aria-hidden>
                            {stageSegments.map((segment, index) => (
                              <span
                                key={index}
                                className={`h-1 flex-1 rounded-full ${
                                  segment === "done"
                                    ? "bg-[#3D1D6E]"
                                    : segment === "active"
                                      ? "animate-pulse bg-[#3D1D6E]/55"
                                      : "bg-[#E9E3F3]"
                                }`}
                              />
                            ))}
                          </div>
                          <span className="shrink-0 text-[9px] font-semibold text-[#5A5270]">
                            {b.stageProgress.replace("{current}", String(stageStep)).replace("{total}", "3")}
                          </span>
                        </div>
                      ) : null}
                      <p
                        className="mt-1 text-[9px] text-[#9C94AE]"
                        title={
                          place.fetched_at
                            ? new Date(place.fetched_at).toLocaleString()
                            : undefined
                        }
                      >
                        {b.lastSynced.replace("{time}", syncAgo)}
                      </p>
                    </div>
                  </div>
                  <div className="relative shrink-0">
                    <button
                      type="button"
                      aria-label={b.actionsFor.replace("{name}", name)}
                      aria-expanded={menuId === place.id}
                      onClick={() => setMenuId((v) => v === place.id ? null : place.id)}
                      className={`rounded-[8px] px-2 py-1 text-[15px] leading-none text-[#3B2D5E] transition hover:bg-[#F4F2F7] active:translate-y-[2px] active:scale-[0.98] ${FOCUS}`}
                    >
                      ⋯
                    </button>
                    {menuId === place.id ? (
                      <div className="absolute right-0 top-full z-20 mt-1 w-44 rounded-[8px] border border-[var(--ui-line)] bg-white p-1 shadow-[0_2px_8px_rgba(20,16,31,0.10)]">
                        {benchReady ? (
                          <Link
                            href={`/dashboard/benchmark/compare?vs=${encodeURIComponent(`saved:${place.place_id}`)}`}
                            onClick={() => setMenuId(null)}
                            className={`block w-full rounded-[8px] px-2.5 py-2 text-left text-[11px] font-semibold text-[#14101F] transition hover:bg-[#F4F2F7] active:translate-y-[2px] active:scale-[0.98] ${FOCUS}`}
                          >
                            {b.compareAction}
                          </Link>
                        ) : (
                          <button type="button" disabled className="w-full rounded-[8px] px-2.5 py-2 text-left text-[11px] font-semibold text-[#5A5270]">{b.notReadyForBenchmarking}</button>
                        )}
                        <button
                          type="button"
                          onClick={() => { setMenuId(null); void toggleHeatmap(place); }}
                          disabled={fetching}
                          className={`w-full rounded-[8px] px-2.5 py-2 text-left text-[11px] font-semibold text-[#14101F] transition hover:bg-[#F4F2F7] active:translate-y-[2px] active:scale-[0.98] ${FOCUS}`}
                        >
                          {place.in_heatmap ? b.removeFromHeatmap : b.addToHeatmap}
                        </button>
                        {!detailsReady && !fetching ? (
                          <button
                            type="button"
                            onClick={() => { setMenuId(null); void refresh(place); }}
                            className={`w-full rounded-[8px] px-2.5 py-2 text-left text-[11px] font-semibold text-[#14101F] transition hover:bg-[#F4F2F7] active:translate-y-[2px] active:scale-[0.98] ${FOCUS}`}
                          >
                            {b.fetchDetails}
                          </button>
                        ) : null}
                        <button
                          type="button"
                          onClick={() => { setMenuId(null); void remove(place.place_id); }}
                          disabled={fetching}
                          className={`w-full rounded-[8px] px-2.5 py-2 text-left text-[11px] font-semibold text-red-600 transition hover:bg-[#F4F2F7] active:translate-y-[2px] active:scale-[0.98] ${FOCUS}`}
                        >
                          {b.removeFromBench}
                        </button>
                      </div>
                    ) : null}
                  </div>
                </div>
                {fetching ? (
                  <div className="mt-auto rounded-[8px] border border-[#E9E3F3] bg-[#F4F2F7] px-3 py-2">
                    <p className="text-[10px] font-semibold text-[#3D1D6E]">{b.fetchingLastWeek}</p>
                    <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-[#E9E3F3]"><div className="h-full w-2/3 animate-pulse rounded-full bg-[#3D1D6E]" /></div>
                  </div>
                ) : (
                  <div className="mt-auto flex flex-wrap items-center gap-2 border-t border-[var(--ui-line)] pt-4">
                    {benchReady ? (
                      <Link
                        href={`/dashboard/benchmark/compare?main=${encodeURIComponent(`saved:${place.place_id}`)}`}
                        className={`inline-flex h-9 items-center gap-1.5 rounded-[8px] bg-[#3D1D6E] px-4 text-[12px] font-semibold text-white transition-colors hover:bg-[#4A2A80] active:translate-y-[1px] ${FOCUS}`}
                      >
                        <svg viewBox="0 0 16 16" fill="none" className="h-3.5 w-3.5" aria-hidden>
                          <path d="M6 3h7v7M13 3L5 11" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
                        </svg>
                        {b.open}
                      </Link>
                    ) : (
                      <button type="button" disabled className="inline-flex h-9 items-center gap-1.5 rounded-[8px] bg-[#3D1D6E]/30 px-4 text-[12px] font-semibold text-white">
                        <svg viewBox="0 0 16 16" fill="none" className="h-3.5 w-3.5" aria-hidden>
                          <path d="M6 3h7v7M13 3L5 11" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
                        </svg>
                        {b.open}
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => void refresh(place)}
                      disabled={fetching}
                      className={`inline-flex h-9 items-center gap-1.5 rounded-[8px] border border-[#E8E3F0] bg-white px-3 text-[12px] font-medium text-[#5A5270] transition-colors hover:bg-[#F4F2F7] disabled:opacity-50 ${FOCUS}`}
                    >
                      <svg viewBox="0 0 16 16" fill="none" className="h-3.5 w-3.5" aria-hidden>
                        <path d="M13.5 2.5v4h-4M2.5 13.5v-4h4M2.5 9.5a5 5 0 0 1 8.5-3.5M13.5 6.5a5 5 0 0 1-8.5 3.5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
                      </svg>
                      {fetching ? b.syncing : b.sync}
                    </button>
                  </div>
                )}
              </article>
              );
            })}
          </div>
          {hasMoreSaved ? (
            <div className="mt-3 flex justify-center">
              <button
                type="button"
                onClick={() => setShowAllSaved((v) => !v)}
                aria-expanded={showAllSaved}
                className={`inline-flex min-h-11 items-center rounded-[8px] border border-[#3D1D6E]/25 bg-white px-4 text-[11px] font-bold text-[#3D1D6E] hover:bg-[#F4F2F7] ${FOCUS}`}
              >
                {showAllSaved ? b.showLess : b.showMore}
              </button>
            </div>
          ) : null}
          </>
        )}
      </section>

      {/* 5 — Your own locations, for self-benchmarking */}
      <section className="mt-8" aria-label="Your own locations">
        <OwnLocations />
      </section>
    </div>
  );
}
