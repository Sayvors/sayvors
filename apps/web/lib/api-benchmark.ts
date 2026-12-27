/** Benchmark API client — free Google Maps search and the tenant's saved bench. */
import { apiFetch } from "@/lib/api-rag";

export interface PlaceResult {
  place_id: string;
  name: string | null;
  address: string | null;
  rating: number | null;
  review_count: number | null;
  latitude: number | null;
  longitude: number | null;
  types: string[];
  // Canonical Maps URL from search. Carries the feature id used by the free
  // place-detail and review endpoints.
  maps_url?: string | null;
  /** Google place photo URL, used as the saved card's logo/avatar. */
  thumbnail?: string | null;
}

export interface BenchmarkSearchResponse {
  query: string;
  location: { city?: string | null; country?: string | null };
  nearby: PlaceResult[];
  other: PlaceResult[];
}

export interface PlaceDetails extends PlaceResult {
  reviews: {
    rating: number | null;
    text: string | null;
    publish_time: string | null;
    author: string | null;
    author_photo?: string | null;
    owner_answer?: string | null;
    owner_answer_time?: string | null;
    review_id?: string | null;
  }[];
  photos: { name: string; width: number | null; height: number | null }[];
  saved_id: string;
  label: string | null;
}

export interface SavedPlace {
  id: string;
  place_id: string;
  label: string | null;
  notes: string | null;
  name: string | null;
  rating: number | null;
  review_count: number | null;
  latitude: number | null;
  longitude: number | null;
  in_heatmap: boolean;
  in_bench_set: boolean;
  fetched_at: string | null;
  /** Search metadata is enough to open a card before reviews finish loading. */
  details_ready?: boolean;
  /** True when details and topic sentiment are ready for benchmarking. */
  benchmark_ready?: boolean;
  /** Number of window reviews already cached for this place. */
  reviews_cached?: number;
  /** True when the local classifier has written topic sentiment counts. */
  topics_classified?: boolean;
  /** Honest per-card stage: details → sentiment → ready, or failed. */
  readiness_stage?: "ready" | "failed" | "details" | "sentiment" | "unknown";
  last_scrape_error: string | null;
  created_at: string | null;
  updated_at?: string | null;
  maps_url?: string | null;
  /** Google place photo URL, used as the card avatar; falls back to initials. */
  thumbnail?: string | null;
  /** Google Maps address returned by the search/scrape; shown on the card. */
  address?: string | null;
}

/** A card is usable when search metadata or a completed refresh exists, unless
 *  the last refresh failed. Older API responses fall back to `fetched_at`.
 */
export function isSavedPlaceReady(
  place: Pick<SavedPlace, "details_ready" | "fetched_at" | "last_scrape_error">,
): boolean {
  if (place.last_scrape_error) return false;
  if (typeof place.details_ready === "boolean") return place.details_ready;
  return Boolean(place.fetched_at);
}

/** Benchmarking requires details plus computed topic sentiment. */
export function isSavedPlaceBenchmarkReady(
  place: Pick<SavedPlace, "details_ready" | "fetched_at" | "last_scrape_error" | "benchmark_ready">,
): boolean {
  if (!isSavedPlaceReady(place)) return false;
  if (typeof place.benchmark_ready === "boolean") return place.benchmark_ready;
  return true;
}

export type BenchmarkReadinessStage = "ready" | "failed" | "details" | "sentiment" | "unknown";

/** One honest stage for the saved-business card, with a fallback for older APIs. */
export function savedPlaceStage(
  place: Pick<
    SavedPlace,
    "details_ready" | "fetched_at" | "last_scrape_error" | "benchmark_ready" | "readiness_stage"
  >,
): BenchmarkReadinessStage {
  if (place.last_scrape_error) return "failed";
  if (isSavedPlaceBenchmarkReady(place)) return "ready";
  if (place.readiness_stage) return place.readiness_stage;
  if (!isSavedPlaceReady(place)) return "details";
  return "sentiment";
}

export async function searchPlaces(query: string): Promise<BenchmarkSearchResponse> {
  // The free map RPC answers in ~2s. 30s is headroom for a slow route/proxy,
  // not the old browser-scraper's two-minute wait.
  const res = await apiFetch(
    `/api/v1/benchmark/search?q=${encodeURIComponent(query)}`,
    {},
    30000,
  ) as any;
  if (Array.isArray(res)) {
    return { query, location: {}, nearby: res, other: [] };
  }
  return {
    query: res?.query ?? query,
    location: res?.location ?? {},
    nearby: Array.isArray(res?.nearby) ? res.nearby : [],
    other: Array.isArray(res?.other) ? res.other : [],
  };
}

export function fetchSavedPlaces(): Promise<SavedPlace[]> {
  return apiFetch("/api/v1/benchmark/places");
}

export function saveBenchmarkPlace(input: {
  place_id: string;
  label?: string | null;
  notes?: string | null;
  latitude?: number | null;
  longitude?: number | null;
  rating?: number | null;
  review_count?: number | null;
  maps_url?: string | null;
  thumbnail?: string | null;
}): Promise<SavedPlace> {
  return apiFetch("/api/v1/benchmark/places", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

export function setBenchmarkHeatmap(placeId: string, enabled?: boolean): Promise<SavedPlace> {
  const query = enabled === undefined ? "" : `?enabled=${enabled}`;
  return apiFetch(`/api/v1/benchmark/places/${encodeURIComponent(placeId)}/heatmap${query}`, {
    method: "POST",
  });
}

export function setBenchmarkSet(placeId: string, enabled: boolean): Promise<SavedPlace> {
  return apiFetch(`/api/v1/benchmark/places/${encodeURIComponent(placeId)}/bench-set?enabled=${enabled}`, {
    method: "POST",
  });
}

export function getBenchmarkPlaceDetails(placeId: string): Promise<PlaceDetails> {
  return apiFetch(`/api/v1/benchmark/places/${encodeURIComponent(placeId)}/details`);
}

export function refreshBenchmarkPlace(placeId: string): Promise<SavedPlace> {
  return apiFetch(`/api/v1/benchmark/places/${encodeURIComponent(placeId)}/refresh`, {
    method: "POST",
  });
}

export function deleteBenchmarkPlace(placeId: string): Promise<{ deleted: boolean }> {
  return apiFetch(`/api/v1/benchmark/places/${encodeURIComponent(placeId)}`, {
    method: "DELETE",
  });
}

/* ── Focused keywords (Google-topic radar) ───────────────────────────── */

export interface FocusedKeyword {
  id: string;
  keyword: string;
  created_at: string | null;
  updated_at: string | null;
}

export interface FocusedKeywordInsight {
  keyword: string;
  total: number;
  positive: number;
  neutral: number;
  negative: number;
  /** Locations whose window topics include this keyword. */
  locations: number;
}

export interface FocusedAvailableTopic {
  keyword: string;
  total: number;
  locations: number;
}

export function fetchFocusedKeywords(): Promise<FocusedKeyword[]> {
  return apiFetch("/api/v1/benchmark/focused-keywords");
}

export function addFocusedKeyword(keyword: string): Promise<FocusedKeyword> {
  return apiFetch("/api/v1/benchmark/focused-keywords", {
    method: "POST",
    body: JSON.stringify({ keyword }),
  });
}

export function removeFocusedKeyword(id: string): Promise<{ deleted: boolean }> {
  return apiFetch(`/api/v1/benchmark/focused-keywords/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
}

export function fetchFocusedKeywordInsights(): Promise<FocusedKeywordInsight[]> {
  return apiFetch("/api/v1/benchmark/focused-keywords/insights");
}

export function fetchFocusedAvailableTopics(): Promise<FocusedAvailableTopic[]> {
  return apiFetch("/api/v1/benchmark/focused-keywords/available");
}

/* ── Two-sided comparison ─────────────────────────────────────────────── */

export type CompareKind = "saved" | "own";

/** URL-safe subject id: `saved:<place_id>` or `own:<channel_id>`. */
export function subjectKey(kind: CompareKind, id: string): string {
  return `${kind}:${id}`;
}

export interface ComparisonSubject {
  key: string;
  kind: CompareKind | "unknown";
  id: string;
  available: boolean;
  reason: string | null;
  name: string | null;
  address: string | null;
  maps_url?: string | null;
  verified: boolean;
  data_source: "google_places" | "sayvors_analytics";
  metrics: {
    total_reviews: number | null;
    reviews_last_day: number | null;
    reviews_last_week: number | null;
    reviews_last_month: number | null;
    reviews_last_year: number | null;
    avg_rating: number | null;
    total_ratings: number | null;
    five_star: number | null;
    four_star: number | null;
    one_star: number | null;
    /** Population used for star-share percentages: sample size or lifetime total. */
    star_share_base: number | null;
    impressions: number | null;
    calls: number | null;
    /* Window-only facts; the window comes from the admin config. */
    period_reviews: number | null;
    /** How the period count was derived: snapshot delta, stored rows or sample. */
    period_reviews_basis?: "provider_delta" | "sampled" | "stored_rows" | null;
    rating_change: number | null;
    period_impressions: number | null;
    period_calls: number | null;
    /** Review evidence actually scanned, capped at 250 per place. */
    sample_size?: number | null;
    sample_capped?: boolean;
    /** @deprecated Never emitted by the window-based API; legacy components only. */
    period_avg_rating?: number | null;
    /** @deprecated Never emitted by the window-based API; legacy components only. */
    prev_period_reviews?: number | null;
    prev_period_avg_rating?: number | null;
    period_reviews_delta?: number | null;
    period_avg_rating_delta?: number | null;
  };
  location?: {
    latitude: number | null;
    longitude: number | null;
    distance_km: number | null;
    category: string | null;
  };
  freshness?: {
    fetched_at: string | null;
    age_seconds: number | null;
    source: string | null;
    stale: boolean | null;
  };
  facts: {
    positive_pct: number | null;
    negative_pct: number | null;
    branch: string | null;
    services: string[];
    top_problems: string[];
    named_team: { name: string; mentions: number; positive: number }[];
  };
  notes: string[];
  /** Cohort tags from the channel's metadata; own subjects only, [] otherwise. */
  tags: string[];
}

export function fetchComparison(subjects: string[]): Promise<ComparisonResponse> {
  const q = subjects.map((s) => `subjects=${encodeURIComponent(s)}`).join("&");
  return apiFetch(`/api/v1/benchmark/compare?${q}`);
}

export interface ComparisonResponse {
  /** Admin-owned window, resolved server-side; the UI never hardcodes 90. */
  window_days: number;
  window_label: string;
  days: number;
  subjects: ComparisonSubject[];
  summary: CompareSummary | null;
  distribution: CompareDistribution;
  pressure?: PressureRow[];
}

/* ── North-star summary + distribution (computed server-side) ────────── */

export type Health = "good" | "warn" | "bad";

export interface CompareSummary {
  rank: number;
  of: number;
  own: { key: string; name: string | null };
  leader: { key: string; name: string | null };
  gaps: Partial<Record<"avg_rating" | "reviews_per_month" | "total_reviews" | "positive_pct", number | null>>;
  health: Health;
}

export interface DistributionRow {
  best: { name: string; value: number };
  median: number;
  worst: { name: string; value: number };
  gap: number;
  values: number[];
  max_scale: number | null;
}

export type CompareDistribution = Record<string, DistributionRow>;

export interface PressureRow {
  key: string;
  name: string | null;
  score: number;
  confidence: number;
  distance_km: number | null;
  rating_gap: number | null;
  velocity_gap: number | null;
  sentiment_gap: number | null;
}

/* ── Stored history ───────────────────────────────────────────────────── */

export interface HistoryPoint {
  at: string | null;
  rating: number | null;
  reviews: number | null;
}

export interface SubjectHistory {
  key: string;
  kind: CompareKind | "unknown";
  name: string | null;
  points: HistoryPoint[];
}

export function fetchHistory(
  subjects: string[],
  days?: number,
  points = 12
): Promise<{ days: number; window_days: number; window_label: string; points: number; subjects: SubjectHistory[] }> {
  const q = subjects.map((s) => `subjects=${encodeURIComponent(s)}`).join("&");
  const window = days == null ? "" : `&days=${days}`;
  return apiFetch(`/api/v1/benchmark/history?${q}${window}&points=${points}`);
}

export interface MonthlySummaryPoint {
  month_start: string;
  month_end: string;
  review_count: number;
  avg_rating: number | null;
  rating_counts: Record<string, number>;
  positive_count: number;
  neutral_count: number;
  negative_count: number;
  replied_count: number;
  response_rate: number | null;
  topic_summary: { name: string; mentions: number; positive: number; neutral: number; negative: number }[];
  problem_summary: { name: string; mentions: number; positive: number; neutral: number; negative: number }[];
  coverage_capped: boolean;
  source_window_days: number | null;
  computed_at: string | null;
}

export interface SubjectMonthlySummary {
  key: string;
  kind: CompareKind | "unknown";
  name: string | null;
  months: MonthlySummaryPoint[];
}

export function fetchMonthlySummaries(
  subjects: string[],
  months = 12
): Promise<{ months: number; subjects: SubjectMonthlySummary[] }> {
  const q = subjects.map((s) => `subjects=${encodeURIComponent(s)}`).join("&");
  return apiFetch(`/api/v1/benchmark/monthly-summaries?${q}&months=${months}`);
}

/* ── Reviews table ─────────────────────────────────────────────────────── */

export interface SubjectReviews {
  key: string;
  name: string | null;
  summary: {
    total: number | null;
    /** Number of rows returned by this page request. */
    sampled: number;
    /** Reviews inside the admin window, before the 250 cap where applicable. */
    window_total: number;
    answered: number;
    unanswered: number;
    response_rate: number | null;
    sample_capped: boolean;
    evidence_basis: "cached_sample" | "stored_window" | "stored_lifetime" | "unavailable";
  };
  reviews: {
    rating: number | null;
    time: string | null;
    sentiment: string;
    text: string;
    author?: string | null;
    author_photo?: string | null;
    answered: boolean;
    owner_answer?: string | null;
    owner_answer_time?: string | null;
    problems?: string[];
  }[];
}

export function fetchReviews(subjects: string[], limit = 50): Promise<{
  window_days: number;
  window_label: string;
  subjects: SubjectReviews[];
}> {
  const q = subjects.map((s) => `subjects=${encodeURIComponent(s)}`).join("&");
  return apiFetch(`/api/v1/benchmark/reviews?${q}&limit=${limit}`);
}

/* ── Google Maps review topics ───────────────────────────────────────── */

export interface ReviewTopic {
  id: string;
  keyword: string;
  total: number;
  positive: number;
  neutral: number;
  negative: number;
}

export interface ReviewTopicSubject {
  key: string;
  name: string | null;
  kind: CompareKind | "unknown";
  status: "ready" | "unavailable";
  sample_size: number;
  topics: ReviewTopic[];
  topics_ready?: boolean;
  error_code?: string | null;
}

export interface ReviewTopicsResponse {
  window_days: number;
  window_label: string;
  subjects: ReviewTopicSubject[];
}

export function fetchReviewTopics(
  subjects: string[],
  signal?: AbortSignal,
): Promise<ReviewTopicsResponse> {
  const q = subjects.map((s) => `subjects=${encodeURIComponent(s)}`).join("&");
  return apiFetch(`/api/v1/benchmark/topics?${q}`, {
    signal,
    headers: { "X-Requested-With": "XMLHttpRequest" },
  });
}

/** Arabic display labels for topic keywords (AI, cached server-side). */
export async function fetchTopicLabels(keywords: string[]): Promise<Record<string, string>> {
  const q = keywords.map((k) => `keywords=${encodeURIComponent(k)}`).join("&");
  const data = await apiFetch(`/api/v1/benchmark/topic-labels?${q}`);
  return (data?.labels ?? {}) as Record<string, string>;
}

/* ── Dynamic review themes ─────────────────────────────────────────────── */

export type ReviewThemeStatus = "ready" | "pending" | "unavailable" | "error";
export type ReviewThemeSentiment = "positive" | "negative" | "mixed" | "neutral";

export interface ReviewThemeSubject {
  key: string;
  name: string | null;
  kind: CompareKind | "unknown";
  status: ReviewThemeStatus;
  sample_size: number;
  sample_hash: string | null;
  analyzed_at: string | null;
  retry_after_seconds: number;
  source?: "llm" | "local";
  error_code?: string | null;
  error_message?: string | null;
}

export interface ReviewThemeQuote {
  review_id: string;
  quote: string;
  review_text: string;
  rating: number | null;
  author: string | null;
  author_photo: string | null;
  reviewed_at: string | null;
  review_url: string | null;
}

export interface ReviewThemeCell {
  mentions: number;
  sample_size: number;
  percentage: number;
  positive: number;
  neutral: number;
  negative: number;
  quotes: ReviewThemeQuote[];
}

export interface ReviewThemeRow {
  key: string;
  label: string;
  sentiment: ReviewThemeSentiment;
  cells: Record<string, ReviewThemeCell>;
  /** Server-computed comparison values; the UI falls back to ready cells. */
  own_pct?: number | null;
  peer_median_pct?: number | null;
  gap_pct?: number | null;
  max_mentions?: number;
}

export interface ReviewThemesResponse {
  /** Present in API responses; optional for local component fixtures. */
  window_days?: number;
  window_label?: string;
  subjects: ReviewThemeSubject[];
  rows: ReviewThemeRow[];
}

export function fetchReviewThemes(
  subjects: string[],
  mainKey: string | null,
  signal?: AbortSignal,
): Promise<ReviewThemesResponse> {
  const q = subjects.map((s) => `subjects=${encodeURIComponent(s)}`).join("&");
  const main = mainKey ? `&main=${encodeURIComponent(mainKey)}` : "";
  return apiFetch(`/api/v1/benchmark/themes?${q}${main}`, {
    signal,
    headers: { "X-Requested-With": "XMLHttpRequest" },
  });
}

export function retryReviewThemes(
  subjects: string[],
  mainKey: string | null,
): Promise<ReviewThemesResponse> {
  return apiFetch("/api/v1/benchmark/themes/retry", {
    method: "POST",
    body: JSON.stringify({ subjects, main: mainKey }),
  });
}

/* ── AI summary (fail-open: the endpoint answers with a template fallback) ─ */

export interface AiSummaryResponse {
  summary: string;
  source: "ai" | "template";
}

/** The endpoint accepts at most 6 subjects — the picker's cap; slice anyway. */
const AI_SUMMARY_MAX_SUBJECTS = 6;

export function fetchAiSummary(subjects: string[], lang?: string): Promise<AiSummaryResponse> {
  const body = JSON.stringify({
    subjects: subjects.slice(0, AI_SUMMARY_MAX_SUBJECTS),
    ...(lang ? { lang } : {}),
  });
  return apiFetch("/api/v1/benchmark/ai-summary", {
    method: "POST",
    body,
  });
}
