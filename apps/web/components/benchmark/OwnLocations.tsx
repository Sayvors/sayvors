"use client";

import { useState } from "react";
import Link from "next/link";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { apiFetch } from "@/lib/api-rag";
import { fetchSavedPlaces, saveBenchmarkPlace, type SavedPlace } from "@/lib/api-benchmark";
import VerificationBadge from "@/components/shared/VerificationBadge";
import { useI18n } from "@/lib/i18n/I18nProvider";

interface LocationWithVerification {
  id: string;
  display_name: string | null;
  platform: string;
  place_id: string | null;
  verification: string | null;
}

interface Overview {
  avg_rating: number;
  total_reviews: number;
  response_rate: number;
  reputation_score: number;
}

const FOCUS = "focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-[#3D1D6E]";

export default function OwnLocations() {
  const { t } = useI18n();
  const b = t.benchmark;
  const queryClient = useQueryClient();
  const [menuId, setMenuId] = useState<string | null>(null);
  // Per-location busy set: one card's refresh must not cancel another's.
  const [busyIds, setBusyIds] = useState<string[]>([]);
  const savedQuery = useQuery({ queryKey: ["benchmark", "saved"], queryFn: fetchSavedPlaces });
  const savedPlaces: SavedPlace[] = savedQuery.data ?? [];

  const isOnHeatmap = (placeId: string | null) =>
    Boolean(placeId && savedPlaces.some((p) => p.place_id === placeId && p.in_heatmap));

  async function addToHeatmap(location: {
    id: string; display_name: string | null; place_id: string | null;
    overview: { avg_rating: number; total_reviews: number } | null;
  }) {
    if (!location.place_id) return;
    setBusyIds((ids) => (ids.includes(location.id) ? ids : [...ids, location.id]));
    try {
      await saveBenchmarkPlace({
        place_id: location.place_id,
        label: location.display_name || b.myLocation,
        rating: location.overview?.avg_rating ?? null,
        review_count: location.overview?.total_reviews ?? null,
      });
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["benchmark", "saved"] }),
        queryClient.invalidateQueries({ queryKey: ["benchmark", "own-locations"] }),
      ]);
    } finally {
      setBusyIds((ids) => ids.filter((item) => item !== location.id));
    }
  }

  const query = useQuery({
    queryKey: ["benchmark", "own-locations"],
    queryFn: async () => {
      const data = await apiFetch("/api/v1/channels?limit=100");
      const google = ((data.channels ?? []) as LocationWithVerification[]).filter(
        (c) => c.platform === "google_reviews"
      );
      const withMetrics = await Promise.all(
        google.map(async (channel) => {
          const [overviewResult, verificationResult] = await Promise.all([
            apiFetch(`/api/v1/analytics/overview?days=30&channel_id=${encodeURIComponent(channel.id)}`)
              .catch(() => null),
            apiFetch(`/api/v1/channels/${encodeURIComponent(channel.id)}/verification`)
              .then((v: { status?: string }) => v?.status ?? null)
              .catch(() => null),
          ]);
          return {
            ...channel,
            overview: overviewResult as Overview | null,
            verification: verificationResult,
          };
        })
      );
      return withMetrics;
    },
  });

  const locations = query.data ?? [];

  return (
    <section aria-label={b.yourOwnLocations}>
      <div className="mb-3 flex items-baseline justify-between gap-3">
        <h2 className="text-[14px] font-bold text-[#14101F]">{b.yourOwnLocations}</h2>
        <p className="text-[10px] text-[#3B2D5E]">{b.benchmarkBranches}</p>
      </div>

      {query.isPending ? (
        <p className="text-[12px] text-[#3B2D5E]">{b.loading}</p>
      ) : locations.length === 0 ? (
        <p className="rounded-[8px] border border-dashed border-[#3D1D6E]/20 bg-white px-5 py-8 text-center text-[12px] text-[#3B2D5E]">
          {b.connectGoogle}
        </p>
      ) : (
        // Explicit one column: an implicit track sizes to the card's
        // max-content (nowrap lines), which overflowed a 320px screen.
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          {locations.map((location) => (
            <article
              key={location.id}
              className="group relative rounded-[12px] bg-white p-5 shadow-[0_1px_2px_rgba(20,16,31,0.04)] transition-shadow hover:shadow-[0_4px_12px_rgba(20,16,31,0.08)]"
            >
              <div className="flex items-start gap-2">
                <Link
                  href={`/dashboard/benchmark/compare?main=${encodeURIComponent(`own:${location.id}`)}`}
                  className="min-w-0 flex-1 truncate text-[14px] font-bold text-[#14101F] hover:underline"
                >
                  {location.display_name || b.unnamedLocation}
                </Link>
                <VerificationBadge status={location.verification} compact />
                <div className="relative shrink-0">
                  <button
                    type="button"
                    aria-label={b.actionsFor.replace("{name}", location.display_name || b.unnamedLocation)}
                    aria-expanded={menuId === location.id}
                    onClick={() => setMenuId((v) => v === location.id ? null : location.id)}
                    className={`rounded-[8px] px-2 py-1 text-[15px] leading-none text-[#3B2D5E] hover:bg-[#F4F2F7] ${FOCUS}`}
                  >
                    ⋯
                  </button>
                  {menuId === location.id ? (
                    <div className="absolute right-0 top-full z-20 mt-1 w-44 rounded-[8px] border border-[var(--ui-line)] bg-white p-1 shadow-[0_2px_8px_rgba(20,16,31,0.10)]">
                      <Link
                        href={`/dashboard/benchmark/compare?main=${encodeURIComponent(`own:${location.id}`)}`}
                        onClick={() => setMenuId(null)}
                        className={`block w-full rounded-[8px] px-2.5 py-2 text-left text-[11px] font-semibold text-[#14101F] hover:bg-[#F4F2F7] ${FOCUS}`}
                      >
                        {b.compareAction}
                      </Link>
                      <Link
                        href={`/dashboard/locations?channel=${encodeURIComponent(location.id)}`}
                        onClick={() => setMenuId(null)}
                        className={`block w-full rounded-[8px] px-2.5 py-2 text-left text-[11px] font-semibold text-[#14101F] hover:bg-[#F4F2F7] ${FOCUS}`}
                      >
                        {b.openInLocations}
                      </Link>
                      {location.place_id ? (
                        <a
                          href={`https://www.google.com/maps/place/?q=place_id:${encodeURIComponent(location.place_id)}`}
                          target="_blank"
                          rel="noopener noreferrer"
                          onClick={() => setMenuId(null)}
                          className={`block w-full rounded-[8px] px-2.5 py-2 text-left text-[11px] font-semibold text-[#14101F] hover:bg-[#F4F2F7] ${FOCUS}`}
                        >
                          {b.openInGoogleMaps}
                        </a>
                      ) : null}
                      {location.place_id && !isOnHeatmap(location.place_id) ? (
                        <button
                          type="button"
                          onClick={() => { setMenuId(null); void addToHeatmap(location); }}
                          disabled={busyIds.includes(location.id)}
                          className={`w-full rounded-[8px] px-2.5 py-2 text-left text-[11px] font-semibold text-[#14101F] hover:bg-[#F4F2F7] ${FOCUS}`}
                        >
                          {b.addToHeatmap}
                        </button>
                      ) : null}
                      <button
                        type="button"
                        onClick={() => {
                          setMenuId(null);
                          setBusyIds((ids) =>
                            ids.includes(location.id) ? ids : [...ids, location.id],
                          );
                          void queryClient.invalidateQueries({ queryKey: ["benchmark", "own-locations"] })
                            .finally(() =>
                              setBusyIds((ids) => ids.filter((item) => item !== location.id)),
                            );
                        }}
                        className={`w-full rounded-[8px] px-2.5 py-2 text-left text-[11px] font-semibold text-[#14101F] hover:bg-[#F4F2F7] ${FOCUS}`}
                      >
                        {b.refresh}
                      </button>
                    </div>
                  ) : null}
                </div>
              </div>
              <p className="mt-0.5 truncate text-[10px] text-[#3B2D5E]">{location.place_id || b.noPlaceId}</p>

              <div className="mt-4 grid grid-cols-3 gap-3">
                <div className="rounded-[8px] border border-[#E8E3F0] px-3 py-2.5">
                  <p className="text-[9px] uppercase tracking-wide text-[#7C7392]">{b.rating}</p>
                  <p className="font-display text-[20px] font-bold leading-tight text-[#14101F]">
                    {location.overview ? location.overview.avg_rating.toFixed(1) : "—"}<span className="text-[12px] text-[#F5A623]">★</span>
                  </p>
                </div>
                <div className="rounded-[8px] border border-[#E8E3F0] px-3 py-2.5">
                  <p className="text-[9px] uppercase tracking-wide text-[#7C7392]">{b.reviews.charAt(0).toUpperCase() + b.reviews.slice(1)}</p>
                  <p className="font-display text-[20px] font-bold leading-tight text-[#14101F]">
                    {location.overview?.total_reviews ?? "—"}
                  </p>
                </div>
                <div className="rounded-[8px] border border-[#E8E3F0] px-3 py-2.5">
                  <p className="text-[9px] uppercase tracking-wide text-[#7C7392]">{b.replies}</p>
                  <p className="font-display text-[20px] font-bold leading-tight text-[#14101F]">
                    {location.overview ? `${Math.round(location.overview.response_rate)}%` : "—"}
                  </p>
                </div>
              </div>

              <div className="mt-3 flex flex-wrap items-center gap-2">
                <Link
                  href={`/dashboard/locations?channel=${encodeURIComponent(location.id)}`}
                  className={`rounded-[8px] bg-[#3D1D6E] px-3 py-1.5 text-[11px] font-bold text-white ${FOCUS}`}
                >
                  {b.open}
                </Link>
                <Link
                  href={`/dashboard/benchmark/compare?main=${encodeURIComponent(`own:${location.id}`)}`}
                  className={`rounded-[8px] border border-[#3D1D6E]/25 px-3 py-1.5 text-[11px] font-bold text-[#3D1D6E] ${FOCUS}`}
                >
                  {b.compareAction}
                </Link>
                {location.place_id ? (
                  !isOnHeatmap(location.place_id) ? (
                    <button
                      type="button"
                      onClick={() => void addToHeatmap(location)}
                      disabled={busyIds.includes(location.id)}
                      className={`rounded-[8px] border border-[#3D1D6E]/25 px-3 py-1.5 text-[11px] font-bold text-[#3D1D6E] ${FOCUS}`}
                    >
                      {b.addToHeatmap}
                    </button>
                  ) : (
                    <span className="text-[10px] font-semibold text-[#0E5C36]">{b.onHeatmap}</span>
                  )
                ) : (
                  <span className="text-[10px] text-[#3B2D5E]" title="Google has not supplied a place id for this location">
                    {b.noPlaceIdCannotAdd}
                  </span>
                )}
              </div>
              {busyIds.includes(location.id) ? (
                <span className="ml-2 text-[10px] text-[#3B2D5E]">{b.refreshing}</span>
              ) : null}
            </article>
          ))}
        </div>
      )}
    </section>
  );
}
