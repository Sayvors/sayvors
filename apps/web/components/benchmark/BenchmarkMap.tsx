"use client";

import { useEffect, useMemo } from "react";
import {
  CircleMarker,
  MapContainer,
  Popup,
  TileLayer,
  Tooltip,
  useMap,
} from "react-leaflet";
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

function ratingLabel(place: SavedPlace, noRating: string): string {
  return place.rating != null ? `${place.rating.toFixed(1)}★` : noRating;
}

/** OSM heatmap for saved benchmark places; density is weighted by review volume. */
export default function BenchmarkMap({
  places,
}: {
  places: SavedPlace[];
  apiKey?: string;
  onRetry?: () => void;
}) {
  const { t } = useI18n();
  const b = t.benchmark;
  const located = useMemo(() => locatedPlaces(places), [places]);
  const points = useMemo<LatLng[]>(
    () => located.map((place) => [place.latitude as number, place.longitude as number]),
    [located],
  );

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
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--ui-line)] px-4 py-3">
        <div>
          <h3 className="text-[13px] font-bold text-[#14101F]">{b.heatmapMapTitle}</h3>
          <p className="mt-0.5 text-[11px] text-[#3B2D5E]">
            {b.heatmapMapReady(located.length)}
          </p>
        </div>
        <p className="text-[10px] text-[#6F6685]">{b.heatmapMapCaption}</p>
      </header>

      <div className="relative">
        <MapContainer
          center={center}
          zoom={11}
          scrollWheelZoom
          className="h-[420px] w-full"
          aria-label={b.heatmapMapTitle}
        >
          <TileLayer
            attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors &copy; <a href="https://carto.com/attributions">CARTO</a>'
            url="https://{s}.basemaps.cartocdn.com/light_all/{z}/{x}/{y}{r}.png"
          />
          <FitBounds points={points} />
          {located.map((place) => {
            const tone = toneForRating(place.rating);
            const name = place.label || place.name || place.place_id;
            const radius = Math.max(10, Math.min(24, 8 + Math.sqrt(place.review_count ?? 1) / 1.5));
            return (
              <CircleMarker
                key={place.id}
                center={[place.latitude as number, place.longitude as number]}
                radius={radius}
                pathOptions={{
                  color: "#FFFFFF",
                  weight: 2,
                  fillColor: tone.bg,
                  fillOpacity: 0.55,
                  stroke: true,
                }}
              >
                <Tooltip direction="top" offset={[0, -6]} opacity={1}>
                  <span className="text-[11px] font-semibold">{name}</span>
                </Tooltip>
                <Popup>
                  <div className="min-w-[180px] text-[#14101F]">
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
                  </div>
                </Popup>
              </CircleMarker>
            );
          })}
        </MapContainer>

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