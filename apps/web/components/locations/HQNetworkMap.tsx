"use client";

/* Key-free HQ network map. OpenStreetMap tiles need no API key, unlike the
 * Google Maps component this replaces. Sayvors HQ is the root; every connected
 * Google location is linked back to it with a solid arc. */

import { useEffect, useMemo, useState } from "react";
import L from "leaflet";
import { MapContainer, Marker, Polyline, Popup, TileLayer, useMap } from "react-leaflet";
import { HQ, arcPath, initials, positionFor, type Point } from "@/lib/location-network";
import "leaflet/dist/leaflet.css";

export interface NetworkLocation {
  id: string;
  name: string;
  address: string;
  status?: string;
  rating?: number | null;
  reviews?: number | null;
  is_verified?: boolean | null;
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
}

function escapeHtml(value: string): string {
  return value
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function hqIcon(label: string) {
  return L.divIcon({
    className: "sayvors-hq-pin",
    html: `<div style="display:flex;align-items:center;gap:6px;background:#14101F;color:#fff;border:2px solid #fff;border-radius:999px;padding:5px 10px;font:700 11px/1 system-ui;white-space:nowrap;box-shadow:0 6px 18px rgba(20,16,31,.35)"><span style="width:8px;height:8px;border-radius:99px;background:#B0338A;display:inline-block"></span>${escapeHtml(label)}</div>`,
    iconSize: [0, 0],
    iconAnchor: [0, 26],
  });
}

function branchIcon(name: string) {
  return L.divIcon({
    className: "sayvors-branch-pin",
    html: `<div title="${escapeHtml(name)}" style="display:flex;align-items:center;justify-content:center;width:34px;height:34px;background:#fff;color:#3D1D6E;border:2px solid #3D1D6E;border-radius:10px;font:800 11px/1 system-ui;box-shadow:0 4px 12px rgba(61,29,110,.25)">${escapeHtml(initials(name))}</div>`,
    iconSize: [34, 34],
    iconAnchor: [17, 17],
    popupAnchor: [0, -16],
  });
}

function FitNetwork({ points }: { points: Point[] }) {
  const map = useMap();
  useEffect(() => {
    if (points.length === 0) return;
    const bounds = L.latLngBounds(points.map((p) => [p.lat, p.lng]));
    map.fitBounds(bounds, { padding: [48, 48], maxZoom: 12 });
  }, [map, points]);
  return null;
}

export default function HQNetworkMap({ locations, labels }: { locations: NetworkLocation[]; labels: NetworkLabels }) {
  const [baseLayer, setBaseLayer] = useState<"satellite" | "streets">("satellite");
  const nodes = useMemo(
    () => locations.map((loc, index) => ({
      loc,
      ...positionFor(loc, index),
      icon: branchIcon(loc.name),
    })),
    [locations]
  );
  const hqMarkerIcon = useMemo(() => hqIcon(labels.hq), [labels.hq]);
  const boundsPoints = useMemo(
    () => [HQ, ...nodes.map((node) => node.point)],
    [nodes]
  );

  return (
    <section aria-label={labels.title} className="overflow-hidden rounded-[8px] border border-ink/[0.08] bg-white dark:border-fog/[0.08] dark:bg-[#1d1636]">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-ink/[0.06] px-4 py-3 dark:border-fog/[0.06]">
        <div>
          <h2 className="text-[13px] font-bold text-ink dark:text-fog">{labels.title}</h2>
          <p className="mt-0.5 text-[11px] text-ink/50 dark:text-fog/50">
            {nodes.length > 0
              ? labels.subtitle.replace("{count}", String(nodes.length))
              : labels.empty}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-3 text-[10px] font-semibold text-ink/55 dark:text-fog/55">
          <div className="flex overflow-hidden rounded-[6px] border border-ink/[0.12] dark:border-fog/[0.12]" role="group" aria-label="Map style">
            {(["satellite", "streets"] as const).map((style) => (
              <button
                key={style}
                type="button"
                aria-pressed={baseLayer === style}
                onClick={() => setBaseLayer(style)}
                className={`px-2 py-1 transition focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-deep-violet ${
                  baseLayer === style
                    ? "bg-deep-violet text-white"
                    : "bg-white text-ink/60 hover:bg-ink/[0.04] dark:bg-[#1d1636] dark:text-fog/60"
                }`}
              >
                {style === "satellite" ? labels.satellite : labels.streets}
              </button>
            ))}
          </div>
          <span className="flex items-center gap-1.5">
            <span className="h-2 w-2 rounded-full bg-[#B0338A]" /> {labels.hq}
          </span>
          <span className="flex items-center gap-1.5">
            <span className="h-2 w-2 rounded-full border border-deep-violet bg-white" /> {labels.verified}
          </span>
        </div>
      </div>

      {nodes.length === 0 ? (
        <p className="p-6 text-center text-[12px] text-ink/45 dark:text-fog/45">{labels.empty}</p>
      ) : (
        <>
          <MapContainer
            center={[HQ.lat, HQ.lng]}
            zoom={10}
            scrollWheelZoom={false}
            className="h-[420px] w-full"
            style={{ background: "#f1f2f5" }}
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
            {nodes.map((node, index) => (
              <Polyline
                key={`arc-${node.loc.id}`}
                positions={arcPath(HQ, node.point, index).map((p) => [p.lat, p.lng])}
                pathOptions={{ color: "#3D1D6E", weight: 2, opacity: 0.45 }}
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
              >
                <Popup>
                  <div style={{ maxWidth: 240, font: "12px/1.45 system-ui", color: "#14101F" }}>
                    <strong>{escapeHtml(node.loc.name)}</strong>
                    <br />
                    <span style={{ color: "#6b6478" }}>{escapeHtml(node.loc.address)}</span>
                    <br />
                    <span style={{ display: "inline-block", marginTop: 6, padding: "2px 6px", borderRadius: 4, background: "#F4F2F7", fontWeight: 700 }}>
                      {node.loc.rating != null ? `${node.loc.rating.toFixed(1)}★` : "—"}
                    </span>
                    <span style={{ marginLeft: 6, color: "#6b6478" }}>
                      {node.loc.reviews ?? 0} reviews
                    </span>
                    <br />
                    <span style={{ display: "inline-block", marginTop: 6, padding: "2px 6px", borderRadius: 4, background: node.loc.is_verified ? "#ECFDF3" : "#FFF7E6", color: node.loc.is_verified ? "#116631" : "#8A5A00", fontWeight: 700 }}>
                      {node.loc.is_verified ? labels.verified : labels.unverified}
                    </span>
                    {node.approximate && (
                      <div style={{ marginTop: 6, color: "#9a8fae", fontSize: 10 }}>
                        {labels.approximate}
                      </div>
                    )}
                  </div>
                </Popup>
              </Marker>
            ))}
            <FitNetwork points={boundsPoints} />
          </MapContainer>
        </>
      )}

      {/* The same hierarchy as a plain list, so the structure is readable
          without relying on colour or map interaction. */}
      {nodes.length > 0 && (
        <div className="border-t border-ink/[0.06] px-4 py-3 dark:border-fog/[0.06]">
          <p className="text-[10px] font-bold uppercase tracking-[0.12em] text-ink/40 dark:text-fog/40">
            {labels.hqDetail}
          </p>
          <ul className="mt-2 space-y-1.5 border-l-2 border-deep-violet/30 pl-4">
            {nodes.map((node) => (
              <li key={node.loc.id} className="flex flex-wrap items-center gap-2 text-[12px]">
                <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-deep-violet" />
                <span className="font-semibold text-ink dark:text-fog">{node.loc.name}</span>
                <span className="text-ink/45 dark:text-fog/45">{node.loc.address}</span>
                <span className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${
                  node.loc.is_verified
                    ? "bg-emerald-100 text-emerald-700"
                    : "bg-amber-100 text-amber-800"
                }`}>
                  {node.loc.is_verified ? labels.verified : labels.unverified}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}
