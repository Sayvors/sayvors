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

function ratingLabel(place: SavedPlace): string {
  return place.rating != null ? `${place.rating.toFixed(1)}★` : "—";
}

function positivePct(place: SavedPlace): number | null {
  return place.topics_classified && place.readiness_stage === "ready" ? null : null;
}

/** Tracks zoom level and updates the tooltip scale CSS variable on the map container. */
function ZoomTracker() {
  const map = useMap();

  useEffect(() => {
    const onZoom = () => {
      const z = map.getZoom();
      const s = Math.min(1, Math.max(0.45, (z - 8) / 5));
      const container = map.getContainer();
      container.style.setProperty("--tooltip-scale", String(s));
    };
    map.on("zoomend", onZoom);
    onZoom();
    return () => {
      map.off("zoomend", onZoom);
    };
  }, [map]);

  return null;
}

/** OSM map for saved benchmark places. Click a marker for a detail dialog. */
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
  const [filter, setFilter] = useState<"all" | "4-5" | "3-4" | "1-3" | "reviews50">("all");

  const filtered = useMemo(() => {
    switch (filter) {
      case "4-5":
        return located.filter((p) => p.rating != null && p.rating! >= 4 && p.rating! < 5);
      case "3-4":
        return located.filter((p) => p.rating != null && p.rating! >= 3 && p.rating! < 4);
      case "1-3":
        return located.filter((p) => p.rating != null && p.rating! < 3);
      case "reviews50":
        return located.filter((p) => (p.review_count ?? 0) >= 50);
      default:
        return located;
    }
  }, [located, filter]);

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

  if (located.length === 0) {
    return (
      <section className="rounded-[8px] border border-[var(--ui-line)] bg-white p-5">
        <h3 className="text-[13px] font-bold text-[#14101F]">{b.heatmapMapTitle}</h3>
        <p className="mt-2 text-[12px] text-[#3B2D5E]">{b.heatmapMapNoLocations}</p>
      </section>
    );
  }

  const center = points[0];
  const bAny = b as Record<string, any>;
  const sentimentPositiveLabel = bAny.market?.sentimentPositive ?? "Positive";
  const sentimentNegativeLabel = bAny.market?.sentimentNegative ?? "Negative";
  const sentimentMixTitle = bAny.compare?.sentimentMixTitle ?? "Sentiment";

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
          {[
            { value: "all", label: "All" },
            { value: "4-5", label: "4-5★" },
            { value: "3-4", label: "3-4★" },
            { value: "1-3", label: "1-3★" },
            { value: "reviews50", label: "50+ reviews" },
          ].map((chip) => (
            <button
              key={chip.value}
              type="button"
              onClick={() => setFilter(chip.value as typeof filter)}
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
          <ZoomTracker />
          {filtered.map((place) => {
            const tone = toneForRating(place.rating);
            const isMain = place.id === mainKey;
            const name = place.label || place.name || place.place_id;
            const radius = Math.max(10, Math.min(26, 8 + Math.sqrt(place.review_count ?? 1) / 1.5));
            const sentimentReady =
              place.benchmark_ready === true || place.topics_classified === true;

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
                {/* Name tooltip — single line, scales with zoom */}
                <Tooltip direction="top" offset={[0, -6]} opacity={1} className="map-tooltip">
                  <span className="map-tooltip-content font-semibold leading-none">{name}</span>
                </Tooltip>
                {/* Detail popup — multi-line, big numbers */}
                <Popup className="map-popup">
                  <div className="map-popup-content min-w-[210px] text-[#14101F]">
                    <div className="flex items-start justify-between gap-2">
                      <div className="flex-1">
                        <p className="text-[13px] font-bold leading-tight">{name}</p>
                        {isMain ? (
                          <p className="mt-0.5 text-[10px] font-bold text-[#3D1D6E] uppercase tracking-wide">
                            {b.myLocation ?? "My location"}
                          </p>
                        ) : null}
                        {place.address ? (
                          <p className="mt-1 text-[10px] leading-snug text-[#6F6685]">{place.address}</p>
                        ) : null}
                      </div>
                    </div>

                    <div className="mt-3 grid grid-cols-2 gap-2">
                      <div className="border border-[var(--ui-line)] bg-[#F4F2F7] rounded-[8px] p-2">
                        <p className="text-[9px] uppercase tracking-wide text-[#6F6685]">{b.rating ?? "Rating"}</p>
                        <p className="text-[16px] font-bold">{ratingLabel(place)}</p>
                      </div>
                      <div className="border border-[var(--ui-line)] bg-[#F4F2F7] rounded-[8px] p-2">
                        <p className="text-[9px] uppercase tracking-wide text-[#6F6685]">{b.totalReviews ?? "Total reviews"}</p>
                        <p className="text-[16px] font-bold">
                          {place.review_count != null ? place.review_count : "—"}
                        </p>
                      </div>
                    </div>

                    <div className="mt-3 border-t border-[var(--ui-line)] pt-3">
                      <p className="text-[9px] uppercase tracking-wide text-[#6F6685]">{sentimentMixTitle}</p>
                      <div className="mt-1 grid grid-cols-2 gap-2">
                        {sentimentReady ? (
                          <>
                            <div className="border border-[#8FC9A9]/30 bg-[#8FC9A9]/10 rounded-[8px] p-2">
                              <p className="text-[9px] uppercase tracking-wide text-[#116631]">{sentimentPositiveLabel}</p>
                              <p className="text-[16px] font-bold text-[#116631]">—%</p>
                            </div>
                            <div className="border border-[#E2A1B2]/30 bg-[#E2A1B2]/10 rounded-[8px] p-2">
                              <p className="text-[9px] uppercase tracking-wide text-[#B3123A]">{sentimentNegativeLabel}</p>
                              <p className="text-[16px] font-bold text-[#B3123A]">—%</p>
                            </div>
                          </>
                        ) : (
                          <div className="col-span-2 border border-[var(--ui-line)]/30 bg-[#F1F2F5] rounded-[8px] p-2 flex items-center gap-2 animate-pulse">
                            <span className="h-3 w-3 rounded-full bg-[#3B2D5E]" aria-hidden />
                            <p className="text-[10px] text-[#6F6685]">
                              Waiting for sentiment computation…
                            </p>
                          </div>
                        )}
                      </div>
                    </div>

                    <Link
                      href={`/dashboard/benchmark/compare?vs=${encodeURIComponent(`saved:${place.place_id}`)}`}
                      className="mt-3 block rounded-[8px] border border-[#3D1D6E]/25 bg-white px-3 py-2 text-[11px] font-bold text-center text-[#3D1D6E] focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-[#3D1D6E]"
                    >
                      {b.compareAction ?? "Compare in Benchmark"} ↗
                    </Link>
                  </div>
                </Popup>
              </CircleMarker>
            );
          })}
        </MapContainer>

        <button
          type="button"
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