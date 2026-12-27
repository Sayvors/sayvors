"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { CircleMarker, MapContainer, Popup, TileLayer, Tooltip, useMap } from "react-leaflet";
import Link from "next/link";
import L from "leaflet";
import { HeatLayer as LeafletHeatLayer } from "leaflet.heat";
import "leaflet/dist/leaflet.css";

import { useI18n } from "@/lib/i18n/I18nProvider";
import { toneForRating } from "@/lib/heatmap-tone";

type LatLng = [number, number];

/** Generic map point so both the saved-places grid and the compare page can
 *  reuse this component without knowing about SavedPlace / ComparisonSubject.
 */
export interface MapPlace {
  id: string;
  place_id: string;
  name: string;
  address?: string | null;
  rating: number | null;
  review_count: number | null;
  latitude: number;
  longitude: number;
  /** 0–100, when sentiment has been computed for the window. */
  positive_pct?: number | null;
  negative_pct?: number | null;
  sentiment_ready?: boolean;
  is_main?: boolean;
  /** Deep link to the compare view for this business; hides the CTA when absent. */
  compare_href?: string;
}

type Variant = "heatmap" | "markers";

/** True density heatmap via leaflet.heat's HeatLayer class.
 *
 *  Key to staying visible at every zoom (per leaflet.heat issues #65/#131/#136):
 *  - maxZoom = the zoom users actually browse at (not the map's 18), so points
 *    reach full weight there instead of being a faint haze.
 *  - radius grows on zoomend so a cluster doesn't collapse into cold dots when
 *    zoomed in.
 *  - transparent 0-stop + cyan-anchored ramp reads on both OSM and satellite.
 */
const HEAT_GRADIENT: Record<number, string> = {
  0.0: "rgba(0,0,0,0)",
  0.2: "rgba(61, 29, 110, 0.35)",
  0.45: "#3D1D6E",
  0.7: "#B0338A",
  1.0: "#FF4F6E",
};

function radiusForZoom(z: number): number {
  // Full footprint at the browsing zoom (13), growing as you zoom in.
  return Math.round(Math.min(55, 20 * Math.pow(1.35, z - 13)));
}

function HeatLayer({ points, weights }: { points: LatLng[]; weights: number[] }) {
  const map = useMap();

  useEffect(() => {
    const maxWeight = Math.max(1, ...weights);
    // leaflet.heat expects [lat, lng, intensity]; normalise review counts 0..1.
    const data: Array<[number, number, number]> = points.map((pt, i) => [
      pt[0],
      pt[1],
      Math.max(0.15, (weights[i] ?? 1) / maxWeight),
    ]);

    const layer = new (LeafletHeatLayer as unknown as new (
      latlngs: Array<[number, number, number]>,
      options: Record<string, unknown>,
    ) => L.Layer)(data, {
      radius: radiusForZoom(map.getZoom()),
      blur: 20,
      maxZoom: 13,
      max: 1,
      minOpacity: 0.06,
      gradient: HEAT_GRADIENT,
    });
    layer.addTo(map);

    const onZoom = () => {
      const r = radiusForZoom(map.getZoom());
      (layer as unknown as { setOptions: (o: Record<string, unknown>) => void }).setOptions({
        radius: r,
        blur: Math.round(r * 0.9),
      });
      (layer as unknown as { redraw: () => void }).redraw();
    };
    map.on("zoomend", onZoom);

    return () => {
      map.off("zoomend", onZoom);
      map.removeLayer(layer);
    };
  }, [map, points, weights]);

  return null;
}

function FitBounds({ points }: { points: LatLng[] }) {
  const map = useMap();

  useEffect(() => {
    if (points.length === 0) return;
    if (points.length === 1) {
      map.setView(points[0], 15, { animate: false });
      return;
    }
    const bounds = L.latLngBounds(points.map(([lat, lng]) => L.latLng(lat, lng)));
    // Tight fit: small padding + high maxZoom so a single-country cluster
    // (e.g. all branches in Saudi) fills the viewport instead of the world.
    map.fitBounds(bounds, { padding: [28, 28], maxZoom: 16, animate: false });
  }, [map, points]);

  return null;
}

/** Writes a --tooltip-scale CSS variable so marker labels shrink when zoomed out. */
function ZoomTracker() {
  const map = useMap();

  useEffect(() => {
    const onZoom = () => {
      const z = map.getZoom();
      const s = Math.min(1, Math.max(0.5, (z - 8) / 5));
      map.getContainer().style.setProperty("--tooltip-scale", String(s));
    };
    map.on("zoomend", onZoom);
    onZoom();
    return () => {
      map.off("zoomend", onZoom);
    };
  }, [map]);

  return null;
}

function ratingLabel(place: MapPlace): string {
  return place.rating != null ? `${place.rating.toFixed(1)}★` : "—";
}

/** OSM map for benchmark places. SSR-safe (no next/dynamic).
 *  - variant="heatmap": true canvas density heatmap of the selected locations.
 *  - variant="markers": rating-coloured markers that open a detail dialog.
 */
export default function BenchmarkMap({
  places,
  variant = "markers",
  height = 420,
  emptyLabel,
}: {
  places: MapPlace[];
  variant?: Variant;
  height?: number;
  emptyLabel?: string;
}) {
  const { t } = useI18n();
  const b = t.benchmark;
  const [mounted, setMounted] = useState(false);
  const [layer, setLayer] = useState<"street" | "satellite">("street");
  useEffect(() => setMounted(true), []);

  const located = useMemo(
    () =>
      places.filter(
        (p) => Number.isFinite(p.latitude) && Number.isFinite(p.longitude),
      ),
    [places],
  );
  const points = useMemo<LatLng[]>(
    () => located.map((p) => [p.latitude, p.longitude]),
    [located],
  );
  const weights = useMemo(
    () => located.map((p) => Math.max(1, p.review_count ?? 1)),
    [located],
  );

  const bAny = b as Record<string, any>;
  const sentimentPositiveLabel = bAny.market?.sentimentPositive ?? "Positive";
  const sentimentNegativeLabel = bAny.market?.sentimentNegative ?? "Negative";
  const sentimentMixTitle = bAny.compare?.sentimentMixTitle ?? "Sentiment";

  // Render nothing map-related until mounted so Leaflet never touches window on the server.
  if (!mounted) {
    return (
      <div
        className="flex items-center justify-center rounded-[8px] border border-[var(--ui-line)] bg-[#F1F2F5] text-[12px] font-semibold text-[#3B2D5E]"
        style={{ height }}
      >
        {b.heatmapMapLoading ?? "Loading map…"}
      </div>
    );
  }

  if (located.length === 0) {
    return (
      <section className="rounded-[8px] border border-[var(--ui-line)] bg-white p-5">
        <h3 className="text-[13px] font-bold text-[#14101F]">{b.heatmapMapTitle}</h3>
        <p className="mt-2 text-[12px] text-[#3B2D5E]">
          {emptyLabel ?? b.heatmapMapNoLocations}
        </p>
      </section>
    );
  }

  const center = points[0];

  return (
    <section className="overflow-hidden rounded-[8px] border border-[var(--ui-line)] bg-white">
      <header className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--ui-line)] px-4 py-3">
        <div>
          <h3 className="text-[13px] font-bold text-[#14101F]">{b.heatmapMapTitle}</h3>
          <p className="mt-0.5 text-[11px] text-[#3B2D5E]">{b.heatmapMapCaption}</p>
        </div>
        <span className="rounded-full bg-[#F4F2F7] px-2.5 py-1 text-[10px] font-semibold text-[#3B2D5E]">
          {located.length} {b.heatmapMapReady(located.length).replace(/^\d+\s*/, "")}
        </span>
      </header>

      <div className="relative">
        <MapContainer
          center={center}
          zoom={11}
          scrollWheelZoom
          style={{ height }}
          className="w-full"
          aria-label={b.heatmapMapTitle}
        >
          {layer === "satellite" ? (
            <TileLayer
              attribution="Tiles &copy; Esri &mdash; Source: Esri, i-cubed, USDA, USGS, AEX, GeoEye, Getmapping, Aerogrid, IGN, IGP, UPR-EGP, and the GIS User Community"
              url="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
            />
          ) : (
            <TileLayer
              attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
              url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
            />
          )}
          <FitBounds points={points} />
          <ZoomTracker />
          {variant === "heatmap" ? (
            <HeatLayer points={points} weights={weights} />
          ) : (
            located.map((place) => {
              const tone = toneForRating(place.rating);
              const name = place.name;
              const radius = Math.max(
                10,
                Math.min(26, 8 + Math.sqrt(place.review_count ?? 1) / 1.5),
              );
              return (
                <CircleMarker
                  key={place.id}
                  center={[place.latitude, place.longitude]}
                  radius={radius}
                  pathOptions={{
                    color: place.is_main ? "#3D1D6E" : "#FFFFFF",
                    weight: place.is_main ? 3 : 2,
                    fillColor: tone.bg,
                    fillOpacity: 0.55,
                    stroke: true,
                  }}
                >
                  <Tooltip direction="top" offset={[0, -6]} opacity={1}>
                    <span className="map-tooltip-content font-semibold leading-none">
                      {name}
                    </span>
                  </Tooltip>
                  <Popup className="map-popup">
                    <div className="map-popup-content min-w-[210px] text-[#14101F]">
                      <p className="text-[13px] font-bold leading-tight">{name}</p>
                      {place.is_main ? (
                        <p className="mt-0.5 text-[10px] font-bold uppercase tracking-wide text-[#3D1D6E]">
                          {b.myLocation ?? "My location"}
                        </p>
                      ) : null}
                      {place.address ? (
                        <p className="mt-1 text-[10px] leading-snug text-[#5A5270]">
                          {place.address}
                        </p>
                      ) : null}

                      <div className="mt-3 grid grid-cols-2 gap-2">
                        <div className="rounded-[8px] border border-[var(--ui-line)] bg-[#F4F2F7] p-2">
                          <p className="text-[9px] uppercase tracking-wide text-[#5A5270]">
                            {b.rating ?? "Rating"}
                          </p>
                          <p className="text-[16px] font-bold">{ratingLabel(place)}</p>
                        </div>
                        <div className="rounded-[8px] border border-[var(--ui-line)] bg-[#F4F2F7] p-2">
                          <p className="text-[9px] uppercase tracking-wide text-[#5A5270]">
                            {b.totalReviews ?? "Total reviews"}
                          </p>
                          <p className="text-[16px] font-bold">
                            {place.review_count != null ? place.review_count : "—"}
                          </p>
                        </div>
                      </div>

                      <div className="mt-3 border-t border-[var(--ui-line)] pt-3">
                        <p className="text-[9px] uppercase tracking-wide text-[#5A5270]">
                          {sentimentMixTitle}
                        </p>
                        <div className="mt-1 grid grid-cols-2 gap-2">
                          {place.sentiment_ready ? (
                            <>
                              <div className="rounded-[8px] border border-[#0F7A52]/30 bg-[#E8F4EE] p-2">
                                <p className="text-[9px] uppercase tracking-wide text-[#0B6B47]">
                                  {sentimentPositiveLabel}
                                </p>
                                <p className="text-[16px] font-bold text-[#0B6B47]">
                                  {place.positive_pct != null
                                    ? `${Math.round(place.positive_pct)}%`
                                    : "—"}
                                </p>
                              </div>
                              <div className="rounded-[8px] border border-[#FF4F6E]/30 bg-[#FDEDEB] p-2">
                                <p className="text-[9px] uppercase tracking-wide text-[#B42318]">
                                  {sentimentNegativeLabel}
                                </p>
                                <p className="text-[16px] font-bold text-[#B42318]">
                                  {place.negative_pct != null
                                    ? `${Math.round(place.negative_pct)}%`
                                    : "—"}
                                </p>
                              </div>
                            </>
                          ) : (
                            <div className="col-span-2 flex animate-pulse items-center gap-2 rounded-[8px] border border-[var(--ui-line)] bg-[#F1F2F5] p-2">
                              <span className="h-3 w-3 rounded-full bg-[#3B2D5E]" aria-hidden />
                              <p className="text-[10px] text-[#5A5270]">
                                {bAny.heatmapSentimentPending ??
                                  "Waiting for sentiment computation…"}
                              </p>
                            </div>
                          )}
                        </div>
                      </div>

                      {place.compare_href ? (
                        <Link
                          href={place.compare_href}
                          className="mt-3 block rounded-[8px] border border-[#3D1D6E]/25 bg-white px-3 py-2 text-center text-[11px] font-bold text-[#3D1D6E] focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-[#3D1D6E]"
                        >
                          {b.compareAction ?? "Compare in Benchmark"} ↗
                        </Link>
                      ) : null}
                    </div>
                  </Popup>
                </CircleMarker>
              );
            })
          )}
        </MapContainer>

        <div className="absolute right-3 top-3 z-[500] flex overflow-hidden rounded-[8px] border border-[var(--ui-line)] bg-white shadow-[0_2px_8px_rgba(20,16,31,0.08)]">
          {(["street", "satellite"] as const).map((option) => (
            <button
              key={option}
              type="button"
              onClick={() => setLayer(option)}
              aria-pressed={layer === option}
              className={`px-3 py-1.5 text-[11px] font-semibold capitalize transition-colors focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-[#3D1D6E] ${
                layer === option
                  ? "bg-[#3D1D6E] text-white"
                  : "text-[#3B2D5E] hover:bg-[#F4F2F7]"
              }`}
            >
              {option === "street"
                ? bAny.heatmapLayerStreet ?? "Street"
                : bAny.heatmapLayerSatellite ?? "Satellite"}
            </button>
          ))}
        </div>

        <div className="pointer-events-none absolute bottom-3 left-3 z-[500] rounded-[8px] border border-[var(--ui-line)] bg-white/95 px-3 py-2 shadow-[0_2px_8px_rgba(20,16,31,0.08)]">
          <p className="text-[10px] font-bold uppercase tracking-wide text-[#3B2D5E]">
            {variant === "heatmap"
              ? bAny.heatmapMapDensity ?? "Review density"
              : bAny.heatmapMapRating ?? "Rating"}
          </p>
          {variant === "heatmap" ? (
            <>
              <div className="mt-1 flex h-2 w-36 overflow-hidden rounded-full" aria-hidden>
                {["rgba(61, 29, 110, 0.35)", "#3D1D6E", "#B0338A", "#FF4F6E"].map((color) => (
                  <span key={color} className="flex-1" style={{ backgroundColor: color }} />
                ))}
              </div>
              <div className="mt-1 flex justify-between text-[9px] font-semibold text-[#5A5270]">
                <span>{bAny.heatmapLow ?? "Low"}</span>
                <span>{bAny.heatmapHigh ?? "High"}</span>
              </div>
            </>
          ) : (
            <div className="mt-1 flex flex-col gap-1 text-[9px] font-semibold text-[#3B2D5E]">
              {[
                { color: "#3D1D6E", label: "5★" },
                { color: "#B0338A", label: "4★" },
                { color: "rgba(255, 79, 110, 0.55)", label: "3★" },
                { color: "#FF4F6E", label: "<3★" },
                { color: "#F1F2F5", label: bAny.heatmapNoRating ?? "No rating" },
              ].map((band) => (
                <span key={band.label} className="flex items-center gap-1.5">
                  <span
                    aria-hidden
                    className="inline-block h-2.5 w-4 rounded-[2px] border border-[#3D1D6E]/10"
                    style={{ backgroundColor: band.color }}
                  />
                  {band.label}
                </span>
              ))}
            </div>
          )}
        </div>
      </div>
    </section>
  );
}