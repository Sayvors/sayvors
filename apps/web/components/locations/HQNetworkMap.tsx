"use client";

/* Key-free HQ network map. OpenStreetMap/Esri tiles need no API key. Sayvors
 * HQ is the root; every connected Google location is linked back to it with a
 * soft arc. The view is an executive atlas: satellite first, quiet chrome,
 * health at a glance, and a detail panel that can open a branch. */

import Link from "next/link";
import dynamic from "next/dynamic";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import L from "leaflet";
import { MapContainer, Marker, Polyline, Popup, TileLayer, useMap } from "react-leaflet";
import { HQ, arcPath, initials, isHttpImageUrl, positionFor, ratingRim, type Point } from "@/lib/location-network";
import "leaflet/dist/leaflet.css";

/* Globe (three.js) is the default view but loads as its own chunk via
 * next/dynamic, so the Leaflet map code stays out of the globe path.
 * ssr:false is legal here: this is a Client Component (see
 * next/dist/docs lazy-loading guide). */
const LocationsGlobe = dynamic(() => import("./LocationsGlobe"), {
  ssr: false,
  loading: () => <div aria-hidden className="h-[440px] w-full animate-pulse bg-[#14101F]" />,
});

/* eslint-disable @typescript-eslint/no-explicit-any */

export interface NetworkLocation {
  id: string;
  name: string;
  address: string;
  status?: string;
  rating?: number | null;
  reviews?: number | null;
  is_verified?: boolean | null;
  /** Published profile photo (backend `logo_url`); null -> initials pin. */
  logoUrl?: string | null;
  mapsUrl?: string | null;
}

export interface NetworkLabels {
  title: string;
  subtitle: string;
  hq: string;
  hqDetail: string;
  approximate: string;
  empty: string;
  verified: string;
  unverified: string;
  satellite: string;
  streets: string;
  globe: string;
  mapView: string;
  globeHint: string;
  globeUnavailable: string;
  globeReset: string;
  avgRating: string;
  totalReviews: string;
  reviewsWord: string;
  verifiedCount: string;
  openLocation: string;
  zoomTo: string;
  allLocations: string;
  connect: string;
  noRating: string;
  nearHq: string;
  all: string;
}

const FOCUS =
  "focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-deep-violet";

function escapeHtml(value: string): string {
  return value
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function hqIcon(label: string) {
  // Sits above the point so it never covers a branch pin in a tight cluster.
  return L.divIcon({
    className: "sayvors-hq-pin",
    html: `<div style="transform:translate(-50%,-100%);display:flex;align-items:center;gap:5px;background:#14101F;color:#fff;border:2px solid #fff;border-radius:999px;padding:5px 9px;font:700 10px/1 system-ui;white-space:nowrap;box-shadow:0 6px 18px rgba(20,16,31,.35)"><img src="/Sayvors_Icon.png" alt="" width="14" height="14" style="display:block;border-radius:4px" />${escapeHtml(label)}</div>`,
    iconSize: [0, 0],
    iconAnchor: [0, 0],
  });
}

function branchIcon(name: string, rating: number | null | undefined, verified: boolean, logoUrl?: string | null) {
  const rim = ratingRim(rating);
  const badge = verified
    ? '<span style="position:absolute;right:-3px;bottom:-3px;width:13px;height:13px;border-radius:999px;background:#2E9E5B;border:2px solid #fff"></span>'
    : "";
  /* With a profile photo the pin is a round photo disc; initials sit behind
   * the image so a failed load still shows the branch lettering. */
  const face = isHttpImageUrl(logoUrl)
    ? `<div title="${escapeHtml(name)}" style="position:relative;display:flex;align-items:center;justify-content:center;width:38px;height:38px;background:#fff;color:#14101F;border:3px solid ${rim};border-radius:999px;font:800 11px/1 system-ui;box-shadow:0 5px 14px rgba(20,16,31,.22);overflow:hidden">${escapeHtml(initials(name))}<img src="${escapeHtml(logoUrl)}" alt="" style="position:absolute;inset:0;width:100%;height:100%;object-fit:cover;display:block" /></div>`
    : `<div title="${escapeHtml(name)}" style="display:flex;align-items:center;justify-content:center;width:38px;height:38px;background:#fff;color:#14101F;border:3px solid ${rim};border-radius:11px;font:800 11px/1 system-ui;box-shadow:0 5px 14px rgba(20,16,31,.22)">${escapeHtml(initials(name))}</div>`;
  return L.divIcon({
    className: "sayvors-branch-pin",
    html: `<div style="position:relative;width:38px;height:38px">
      ${face}
      ${badge}
    </div>`,
    iconSize: [38, 38],
    iconAnchor: [19, 19],
    popupAnchor: [0, -18],
  });
}

function FitNetwork({ points }: { points: Point[] }) {
  const map = useMap();
  useEffect(() => {
    if (points.length === 0) return;
    const bounds = L.latLngBounds(points.map((p) => [p.lat, p.lng]));
    map.fitBounds(bounds, { padding: [48, 48], maxZoom: 13 });
  }, [map, points]);
  return null;
}

function MapBridge({ onReady }: { onReady: (map: any) => void }) {
  const map = useMap();
  useEffect(() => {
    onReady(map);
  }, [map, onReady]);
  return null;
}

export default function HQNetworkMap({
  locations,
  labels,
}: {
  locations: NetworkLocation[];
  labels: NetworkLabels;
}) {
  // Imported directly (no next/dynamic): SSR-safe via this guard, and no
  // stale-chunk/cache-prone dynamic import for the map component.
  const [mounted, setMounted] = useState(false);
  useEffect(() => setMounted(true), []);
  const [baseLayer, setBaseLayer] = useState<"satellite" | "streets">("satellite");
  const [view, setView] = useState<"map" | "globe">("globe");
  const [globeFocus, setGlobeFocus] = useState<{ lat: number; lng: number; nonce: number } | null>(null);
  const [scope, setScope] = useState<"near" | "all">("near");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const mapRef = useRef<any>(null);

  const nodes = useMemo(
    () =>
      locations.map((loc, index) => ({
        loc,
        ...positionFor(loc, index),
        icon: branchIcon(loc.name, loc.rating, Boolean(loc.is_verified), loc.logoUrl),
      })),
    [locations]
  );
  const hqMarkerIcon = useMemo(() => hqIcon(labels.hq), [labels.hq]);
  // A network of branches in one metro is what a tenant wants to see first.
  // Far-away locations are still one click away, but do not force the map to
  // zoom out to a whole country where every pin overlaps.
  const nearNodes = useMemo(
    () =>
      nodes.filter(
        (node) =>
          Math.abs(node.point.lat - HQ.lat) <= 0.3 &&
          Math.abs(node.point.lng - HQ.lng) <= 0.3,
      ),
    [nodes],
  );
  const visibleNodes = useMemo(
    () => (scope === "near" && nearNodes.length > 0 ? nearNodes : nodes),
    [scope, nearNodes, nodes],
  );
  const fitPoints = useMemo(
    () => [HQ, ...visibleNodes.map((node) => node.point)],
    [visibleNodes],
  );
  const selected = nodes.find((node) => node.loc.id === selectedId) ?? null;

  const stats = useMemo(() => {
    const rated = nodes.filter((node) => typeof node.loc.rating === "number");
    const avg = rated.length
      ? rated.reduce((sum, node) => sum + Number(node.loc.rating), 0) / rated.length
      : null;
    return {
      avg: avg == null ? labels.noRating : labels.avgRating.replace("{value}", avg.toFixed(1)),
      reviews: labels.totalReviews.replace(
        "{count}",
        nodes.reduce((sum, node) => sum + (node.loc.reviews ?? 0), 0).toLocaleString(),
      ),
      verified: labels.verifiedCount.replace(
        "{count}",
        String(nodes.filter((node) => node.loc.is_verified).length),
      ),
    };
  }, [nodes, labels.avgRating, labels.totalReviews, labels.verifiedCount, labels.noRating]);

  /* Globe always shows every branch — the near/HQ scope is a flat-map
   * concept (a metro cluster at world zoom is one dot whatever we filter). */
  const globePoints = useMemo(
    () =>
      nodes.map((node) => ({
        id: node.loc.id,
        name: node.loc.name,
        lat: node.point.lat,
        lng: node.point.lng,
        rating: node.loc.rating ?? null,
        verified: Boolean(node.loc.is_verified),
        logoUrl: isHttpImageUrl(node.loc.logoUrl) ? node.loc.logoUrl : null,
      })),
    [nodes],
  );

  const closePanel = useCallback(() => setSelectedId(null), []);
  const handleMapReady = useCallback((map: any) => {
    mapRef.current = map;
  }, []);
  const zoomTo = useCallback(
    (point: Point) => {
      if (view === "globe") {
        setGlobeFocus({ lat: point.lat, lng: point.lng, nonce: Date.now() });
        return;
      }
      const map = mapRef.current;
      if (!map) return;
      map.flyTo([point.lat, point.lng], Math.max(map.getZoom(), 14), { duration: 0.8 });
    },
    [view],
  );

  useEffect(() => {
    if (!selected) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") closePanel();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [selected, closePanel]);

  if (!mounted) {
    return (
      <section
        aria-label={labels.title}
        className="overflow-hidden rounded-[12px] border border-ink/[0.08] bg-white dark:border-fog/[0.08] dark:bg-[#1d1636]"
      >
        <div className="border-b border-ink/[0.06] px-4 py-3 dark:border-fog/[0.06]">
          <h2 className="text-[14px] font-bold text-ink dark:text-fog">{labels.title}</h2>
        </div>
        <div className="h-[440px] animate-pulse bg-ink/[0.04] dark:bg-fog/[0.05]" />
      </section>
    );
  }

  return (
    <section
      aria-label={labels.title}
      className="overflow-hidden rounded-[12px] border border-ink/[0.08] bg-white dark:border-fog/[0.08] dark:bg-[#1d1636]"
    >
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-ink/[0.06] px-4 py-3 dark:border-fog/[0.06]">
        <div className="min-w-0">
          <div className="flex flex-wrap items-baseline gap-2">
            <h2 className="text-[14px] font-bold text-ink dark:text-fog">{labels.title}</h2>
            <span className="rounded-full bg-ink/[0.05] px-2 py-0.5 text-[10px] font-bold tabular-nums text-ink/50 dark:bg-fog/[0.08] dark:text-fog/60">
              {nodes.length}
            </span>
          </div>
          <p className="mt-0.5 text-[11px] text-ink/50 dark:text-fog/50">
            {nodes.length > 0
              ? labels.subtitle.replace("{count}", String(nodes.length))
              : labels.empty}
          </p>
          {nodes.length > 0 ? (
            <div className="mt-2 flex flex-wrap items-center gap-1.5">
              <span className="inline-flex items-center rounded-[8px] bg-ink/[0.04] px-2.5 py-1 text-[10px] font-bold tabular-nums text-ink/70 dark:bg-fog/[0.07] dark:text-fog/70">
                {stats.avg}
              </span>
              <span className="inline-flex items-center rounded-[8px] bg-ink/[0.04] px-2.5 py-1 text-[10px] font-bold tabular-nums text-ink/70 dark:bg-fog/[0.07] dark:text-fog/70">
                {stats.reviews}
              </span>
              <span className="inline-flex items-center gap-1.5 rounded-[8px] bg-ink/[0.04] px-2.5 py-1 text-[10px] font-bold tabular-nums text-ink/70 dark:bg-fog/[0.07] dark:text-fog/70">
                <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-[#2E9E5B]" />
                {stats.verified}
              </span>
            </div>
          ) : null}
        </div>
        <div className="flex flex-wrap items-center gap-3 text-[10px] font-semibold text-ink/55 dark:text-fog/55">
          <div
            className="flex overflow-hidden rounded-[6px] border border-ink/[0.12] dark:border-fog/[0.12]"
            role="group"
            aria-label="Network view"
          >
            {(["map", "globe"] as const).map((option) => (
              <button
                key={option}
                type="button"
                aria-pressed={view === option}
                onClick={() => setView(option)}
                className={`px-2 py-1 transition ${FOCUS} ${
                  view === option
                    ? "bg-deep-violet text-white"
                    : "bg-white text-ink/60 hover:bg-ink/[0.04] dark:bg-[#1d1636] dark:text-fog/60"
                }`}
              >
                {option === "map" ? labels.mapView : labels.globe}
              </button>
            ))}
          </div>
          {view === "globe" ? (
            <span className="hidden lg:inline">{labels.globeHint}</span>
          ) : (
            <>
          <div
            className="flex overflow-hidden rounded-[6px] border border-ink/[0.12] dark:border-fog/[0.12]"
            role="group"
            aria-label="Network scope"
          >
            {(["near", "all"] as const).map((option) => (
              <button
                key={option}
                type="button"
                aria-pressed={scope === option}
                onClick={() => setScope(option)}
                className={`px-2 py-1 transition ${FOCUS} ${
                  scope === option
                    ? "bg-deep-violet text-white"
                    : "bg-white text-ink/60 hover:bg-ink/[0.04] dark:bg-[#1d1636] dark:text-fog/60"
                }`}
              >
                {option === "near" ? labels.nearHq : labels.all}
              </button>
            ))}
          </div>
          <div
            className="flex overflow-hidden rounded-[6px] border border-ink/[0.12] dark:border-fog/[0.12]"
            role="group"
            aria-label="Map style"
          >
            {(["satellite", "streets"] as const).map((style) => (
              <button
                key={style}
                type="button"
                aria-pressed={baseLayer === style}
                onClick={() => setBaseLayer(style)}
                className={`px-2 py-1 transition ${FOCUS} ${
                  baseLayer === style
                    ? "bg-deep-violet text-white"
                    : "bg-white text-ink/60 hover:bg-ink/[0.04] dark:bg-[#1d1636] dark:text-fog/60"
                }`}
              >
                {style === "satellite" ? labels.satellite : labels.streets}
              </button>
            ))}
          </div>
            </>
          )}
          <span className="flex items-center gap-1.5">
            <span className="h-2 w-2 rounded-full bg-[#B0338A]" /> {labels.hq}
          </span>
        </div>
      </div>

      {nodes.length === 0 ? (
        <div className="flex flex-col items-center gap-2 p-8 text-center">
          <p className="text-[12px] text-ink/45 dark:text-fog/45">{labels.empty}</p>
          <Link
            href="/dashboard/locations/new"
            className={`inline-flex h-9 items-center rounded-[8px] bg-deep-violet px-4 text-[11px] font-bold text-white ${FOCUS}`}
          >
            {labels.connect}
          </Link>
        </div>
      ) : (
        <>
          <div className="relative">
            {view === "globe" ? (
              <LocationsGlobe
                points={globePoints}
                selectedId={selectedId}
                focusRequest={globeFocus}
                unavailableLabel={labels.globeUnavailable}
                resetLabel={labels.globeReset}
                hqLabel={labels.hq}
                onSelect={setSelectedId}
                onReset={closePanel}
              />
            ) : (
            <MapContainer
              center={[HQ.lat, HQ.lng]}
              zoom={10}
              scrollWheelZoom={false}
              className="h-[440px] w-full"
              style={{ height: 440, width: "100%", background: "#f1f2f5" }}
            >
              {baseLayer === "satellite" ? (
                <TileLayer
                  key="satellite"
                  attribution='Tiles &copy; Esri &mdash; Source: Esri, i-cubed, USDA, USGS, AEX, GeoEye, Getmapping, Aerogrid, IGN, IGP, UPR-EGP, and the GIS User Community'
                  url="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
                />
              ) : (
                <TileLayer
                  key="streets"
                  attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
                  url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
                />
              )}
              {visibleNodes.map((node, index) => (
                <Polyline
                  key={`arc-${node.loc.id}`}
                  positions={arcPath(HQ, node.point, index).map((p) => [p.lat, p.lng])}
                  pathOptions={{ color: "#3D1D6E", weight: 2, opacity: 0.35 }}
                />
              ))}
              <Marker position={[HQ.lat, HQ.lng]} icon={hqMarkerIcon} zIndexOffset={1000}>
                <Popup>
                  <strong>{labels.hq}</strong>
                  <br />
                  {labels.hqDetail}
                </Popup>
              </Marker>
              {nodes.map((node) => (
                <Marker
                  key={node.loc.id}
                  position={[node.point.lat, node.point.lng]}
                  icon={node.icon}
                  eventHandlers={{ click: () => setSelectedId(node.loc.id) }}
                />
              ))}
              <FitNetwork points={fitPoints} />
              <MapBridge onReady={handleMapReady} />
            </MapContainer>
            )}

            {selected ? (
              <div
                role="region"
                aria-label={selected.loc.name}
                className="absolute bottom-3 left-3 z-[500] w-[min(300px,calc(100%-24px))] rounded-[12px] border border-ink/[0.08] bg-white p-3 shadow-[0_8px_24px_rgba(20,16,31,0.18)] dark:border-fog/[0.1] dark:bg-[#241b42]"
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-2">
                    {isHttpImageUrl(selected.loc.logoUrl) ? (
                      <img
                        src={selected.loc.logoUrl}
                        alt=""
                        className="h-10 w-10 shrink-0 rounded-full border-2 object-cover"
                        style={{ borderColor: ratingRim(selected.loc.rating) }}
                      />
                    ) : null}
                    <div className="min-w-0">
                    <h3
                      dir="auto"
                      className="truncate text-[12px] font-bold text-ink dark:text-fog"
                    >
                      {selected.loc.name}
                    </h3>
                    <p
                      dir="auto"
                      className="mt-0.5 truncate text-[10px] text-ink/45 dark:text-fog/45"
                    >
                      {selected.loc.address}
                    </p>
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={closePanel}
                    aria-label="Close"
                    className={`-mr-1 -mt-1 flex h-7 w-7 shrink-0 items-center justify-center rounded-[6px] text-[15px] text-ink/45 hover:bg-ink/[0.05] dark:text-fog/45 ${FOCUS}`}
                  >
                    ×
                  </button>
                </div>
                <div className="mt-2 flex flex-wrap items-center gap-2 text-[11px]">
                  <span className="font-mono text-[15px] font-bold tabular-nums text-ink dark:text-fog">
                    {selected.loc.rating != null ? selected.loc.rating.toFixed(1) : "—"}
                    <span className="text-[11px] text-[#F5A623]">★</span>
                  </span>
                  <span className="text-ink/45 dark:text-fog/45">
                    {(selected.loc.reviews ?? 0).toLocaleString()} {labels.reviewsWord}
                  </span>
                  <span
                    className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${
                      selected.loc.is_verified
                        ? "bg-emerald-100 text-emerald-700"
                        : "bg-amber-100 text-amber-800"
                    }`}
                  >
                    {selected.loc.is_verified ? labels.verified : labels.unverified}
                  </span>
                </div>
                {selected.approximate ? (
                  <p className="mt-1 text-[10px] text-ink/40 dark:text-fog/40">
                    {labels.approximate}
                  </p>
                ) : null}
                <div className="mt-3 flex flex-wrap gap-2">
                  <Link
                    href={`/dashboard/locations?channel=${encodeURIComponent(selected.loc.id)}`}
                    className={`inline-flex h-8 items-center rounded-[8px] bg-deep-violet px-3 text-[11px] font-bold text-white ${FOCUS}`}
                  >
                    {labels.openLocation}
                  </Link>
                  <button
                    type="button"
                    onClick={() => zoomTo(selected.point)}
                    className={`inline-flex h-8 items-center rounded-[8px] border border-ink/[0.12] px-3 text-[11px] font-bold text-ink dark:border-fog/[0.12] dark:text-fog ${FOCUS}`}
                  >
                    {labels.zoomTo}
                  </button>
                </div>
              </div>
            ) : null}
          </div>

          <details className="border-t border-ink/[0.06] dark:border-fog/[0.06]">
            <summary
              className={`cursor-pointer px-4 py-3 text-[10px] font-bold uppercase tracking-[0.12em] text-ink/45 dark:text-fog/45 ${FOCUS}`}
            >
              {labels.allLocations.replace("{count}", String(nodes.length))}
            </summary>
            <ul className="space-y-1.5 px-4 pb-4">
              {nodes.map((node) => (
                <li key={node.loc.id} className="flex flex-wrap items-center gap-2 text-[12px]">
                  {isHttpImageUrl(node.loc.logoUrl) ? (
                    <img
                      src={node.loc.logoUrl}
                      alt=""
                      className="h-5 w-5 shrink-0 rounded-full border object-cover"
                      style={{ borderColor: ratingRim(node.loc.rating) }}
                    />
                  ) : (
                    <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-deep-violet" />
                  )}
                  <button
                    type="button"
                    onClick={() => {
                      if (!visibleNodes.some((item) => item.loc.id === node.loc.id)) {
                        setScope("all");
                      }
                      setSelectedId(node.loc.id);
                      zoomTo(node.point);
                    }}
                    className={`min-w-0 truncate font-semibold text-ink hover:underline dark:text-fog ${FOCUS}`}
                  >
                    {node.loc.name}
                  </button>
                  <span className="text-ink/45 dark:text-fog/45">{node.loc.address}</span>
                  <span
                    className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${
                      node.loc.is_verified
                        ? "bg-emerald-100 text-emerald-700"
                        : "bg-amber-100 text-amber-800"
                    }`}
                  >
                    {node.loc.is_verified ? labels.verified : labels.unverified}
                  </span>
                </li>
              ))}
            </ul>
          </details>
        </>
      )}
    </section>
  );
}
