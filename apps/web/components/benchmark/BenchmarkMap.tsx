"use client";

import { useEffect, useMemo, useState } from "react";
import { CircleMarker, MapContainer, Popup, TileLayer, Tooltip, useMap } from "react-leaflet";
import Link from "next/link";
import L from "leaflet";
import "leaflet/dist/leaflet.css";

import { useI18n } from "@/lib/i18n/I18nProvider";
import { toneForRating } from "@/lib/heatmap-tone";
import type { SavedPlace } from "@/lib/api-benchmark";

type LatLng = [number, number];

type Filter = "all" | "4-5" | "3-4" | "1-3" | "reviews50";

const FILTER_CHIPS: Array<{ value: Filter; label: string }> = [
  { value: "all", label: "All" },
  { value: "4-5", label: "4-5★" },
  { value: "3-4", label: "3-4★" },
  { value: "1-3", label: "1-3★" },
  { value: "reviews50", label: "50+ reviews" },
];

function locatedPlaces(places: SavedPlace[]): SavedPlace[] {
  return places.filter(
    (place) =>
      typeof place.latitude === "number" &&
      Number.isFinite(place.latitude) &&
      typeof place.longitude === "number" &&
      Number.isFinite(place.longitude),
  );
}

function FitBounds({ points }: { points: LatLng[] }) {
  const map = useMap();

  useEffect(() => {
    if (points.length === 0) return;
    if (points.length === 1) {
      map.setView(points[0], 14, { animate: false });
      return;
    }
    const bounds = L.latLngBounds(points.map(([lat, lng]) => L.latLng(lat, lng)));
    map.fitBounds(bounds, { padding: [40, 40], maxZoom: 15, animate: false });
  }, [map, points]);

  return null;
}

function ratingLabel(place: SavedPlace, noRating: string): string {
  return place.rating != null ? `${place.rating.toFixed(1)}★` : noRating;
}

function filterPlaces(places: SavedPlace[], filter: Filter): SavedPlace[] {
  switch (filter) {
    case "4-5":
      return places.filter((p) => p.rating != null && p.rating! >= 4 && p.rating! < 5);
    case "3-4":
      return places.filter((p) => p.rating != null && p.rating! >= 3 && p.rating! < 4);
    case "1-3":
      return places.filter((p) => p.rating != null && p.rating! < 3);
    case "reviews50":
      return places.filter((p) => (p.review_count ?? 0) >= 50);
    default:
      return places;
  }
}

/** OSM map for saved benchmark places. Density is weighted by review volume; your branch stands out. */
export default function BenchmarkMap({
  places,
  mainKey,
}: {
  places: SavedPlace[];
  mainKey?: string | null;
}) {
  const { t } = useI18n();
  const b = t.benchmark;
  const located = useMemo(() => locatedPlaces(places), [places]);
  const [filter, setFilter] = useState<Filter>("all");

  const filtered = useMemo(() => filterPlaces(located, filter), [located, filter]);
  const points = useMemo<LatLng[]>(
    () => filtered.map((place) => [place.latitude as number, place.longitude as number]),
    [filtered],
  );

  const withRating = filtered.filter((p) => p.rating != null);
  const avgRating =
    withRating.length > 0
      ? withRating.reduce((sum, p) => sum + (p.rating ?? 0), 0) / withRating.length
      : null;
  const totalReviews = filtered.reduce((sum, p) => sum + (p.review_count ?? 0), 0);
  const bestRated = withRating.length > 0 ? withRating.reduce((a, b) => (a.rating ?? 0) > (b.rating ?? 0) ? a : b) : null;
  const mostReviewed = filtered.length > 0 ? filtered.reduce((a, b) => (a.review_count ?? 0) > (b.review_count ?? 0) ? a : b) : null;

  if (located.length === 0) {
    return (
      <section className="rounded-[8px] border border-[var(--ui-line)] bg-white p-5">
        <h3 className="text-[13px] font-bold text-[#14101F]">{b.heatmapMapTitle}</h3>
        <p className="mt-2 text-[12px] text-[#3B2D5E]">{b.heatmapMapNoLocations}</p>
      </section>
    );
  }

  const center = points[0];

  return (
    <section className="overflow-hidden rounded-[8px] border border-[var(--ui-line)] bg-white">
      <header className="flex flex-col gap-3 border-b border-[var(--ui-line)] px-4 py-3">
        <div className="flex flex-wrap items-baseline justify-between gap-3">
          <div>
            <h3 className="text-[13px] font-bold text-[#14101F]">{b.heatmapMapTitle}</h3>
            <p className="mt-0.5 text-[11px] text-[#3B2D5E]">{b.heatmapMapCaption}</p>
          </div>
          <div className="flex items-baseline gap-2">
            <span className="text-[11px] font-bold text-[#3B2D5E]">{filtered.length}</span>
            <span className="text-[10px] text-[#6F6685]">locations</span>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {FILTER_CHIPS.map((chip) => (
            <button
              key={chip.value}
              type="button"
              onClick={() => setFilter(chip.value)}
              aria-pressed={filter === chip.value}
              className={`rounded-full px-2.5 py-1 text-[10px] font-semibold transition-colors ${
                filter === chip.value
                  ? "bg-[#3D1D6E] text-white"
                  : "border border-[var(--ui-line)] bg-white text-[#3B2D5E] hover:bg-[#F4F2F7]"
              }`}
            >
              {chip.label}
            </button>
          ))}
        </div>
      </header>

      <div className="flex gap-3 border-b border-[var(--ui-line)] px-4 py-2 overflow-x-auto scrollbar-hidden">
        <div className="flex items-center gap-2 shrink-0">
          <span className="h-2 w-2 rounded-full bg-[#5FA87A]" aria-hidden />
          <span className="text-[10px] font-semibold text-[#3B2D5E]">
            {avgRating != null ? avgRating.toFixed(1) : "—"}★ avg
          </span>
        </div>
        <div className="flex items-center gap-2 shrink-0">
          <span className="h-2 w-2 rounded-full bg-[#116631]" aria-hidden />
          <span className="text-[10px] font-semibold text-[#3B2D5E]">{totalReviews} {b.reviews ?? "reviews"}</span>
        </div>
        {bestRated && mostReviewed && (
          <>
            <div className="flex items-center gap-2 shrink-0 border-l border-[var(--ui-line)] pl-2">
              <span className="text-[10px] font-semibold text-[#3B2D5E]">
                Best: {bestRated.label || bestRated.name || bestRated.place_id}
              </span>
            </div>
            <div className="flex items-center gap-2 shrink-0 border-l border-[var(--ui-line)] pl-2">
              <span className="text-[10px] font-semibold text-[#3B2D5E]">
                Most reviewed: {mostReviewed.label || mostReviewed.name || mostReviewed.place_id}
              </span>
            </div>
          </>
        )}
      </div>

      <div className="relative flex-1 min-h-0">
        <MapContainer
          center={center}
          zoom={11}
          scrollWheelZoom
          className="h-[420px] w-full"
          aria-label={b.heatmapMapTitle}
        >
          <TileLayer
            attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
            url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
          />
          <FitBounds points={points} />
          {filtered.map((place) => {
            const tone = toneForRating(place.rating);
            const isMain = place.id === mainKey;
            const name = place.label || place.name || place.place_id;
            const radius = Math.max(10, Math.min(26, 8 + Math.sqrt(place.review_count ?? 1) / 1.5));
            return (
              <CircleMarker
                key={place.id}
                center={[place.latitude as number, place.longitude as number]}
                radius={radius}
                pathOptions={{
                  color: isMain ? "#3D1D6E" : "#FFFFFF",
                  weight: isMain ? 3 : 2,
                  fillColor: tone.bg,
                  fillOpacity: 0.55,
                  stroke: true,
                }}
              >
                <Tooltip direction="top" offset={[0, -6]} opacity={1}>
                  <span className="text-[11px] font-semibold">{name}</span>
                </Tooltip>
                <Popup>
                  <div className="min-w-[200px] text-[#14101F]">
                    <p className="text-[13px] font-bold leading-tight">{name}</p>
                    {place.address ? (
                      <p className="mt-1 text-[11px] leading-snug text-[#6F6685]">{place.address}</p>
                    ) : null}
                    <p className="mt-2 text-[12px] font-semibold">
                      {ratingLabel(place, b.heatmapNoRating ?? "No rating")}
                      {place.review_count != null ? (
                        <span className="font-normal text-[#3B2D5E]"> · {place.review_count} {b.reviews ?? "reviews"}</span>
                      ) : null}
                    </p>
                    {isMain ? (
                      <p className="mt-2 text-[10px] font-bold text-[#3D1D6E]">{b.myLocation ?? "My location"}</p>
                    ) : null}
                    <Link
                      href={`/dashboard/benchmark/compare?vs=${encodeURIComponent(`saved:${place.place_id}`)}`}
                      className="mt-3 block rounded-[8px] border border-[#3D1D6E]/25 bg-white px-3 py-1.5 text-[11px] font-bold text-[#3D1D6E] text-center focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-[#3D1D6E]"
                    >
                      Compare in Benchmark ↗
                    </Link>
                  </div>
                </Popup>
              </CircleMarker>
            );
          })}
        </MapContainer>

        <button
          type="button"
          onClick={() => {
            const map = document.querySelector(".leaflet-container");
            // Trigger fitBounds via re-render is handled by FitBounds on points change;
            // here we just rely on the component remounting if points change.
          }}
          className="absolute top-3 right-3 z-[500] rounded-[8px] border border-[var(--ui-line)] bg-white px-3 py-2 text-[11px] font-semibold text-[#3B2D5E] shadow-[0_2px_8px_rgba(20,16,31,0.08)] focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-[#3D1D6E]"
        >
          Reset view
        </button>

        <div className="pointer-events-none absolute bottom-3 left-3 z-[500] rounded-[8px] border border-[var(--ui-line)] bg-white/95 px-3 py-2 shadow-[0_2px_8px_rgba(20,16,31,0.08)]">
          <p className="text-[10px] font-bold uppercase tracking-wide text-[#3B2D5E]">{b.heatmapMapDensity ?? "Review density"}</p>
          <div className="mt-1 flex h-2 w-36 overflow-hidden rounded-full" aria-hidden>
            {["#8FD3FF", "#7AE7A7", "#FFE082", "#FF9F6E", "#FF4F6E"].map((color) => (
              <span key={color} className="flex-1" style={{ backgroundColor: color }} />
            ))}
          </div>
          <div className="mt-1 flex justify-between text-[9px] font-semibold text-[#6F6685]">
            <span>{b.heatmapLow ?? "Low"}</span>
            <span>{b.heatmapHigh ?? "High"}</span>
          </div>
        </div>
      </div>
    </section>
  );
}