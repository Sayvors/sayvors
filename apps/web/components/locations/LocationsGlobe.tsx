"use client";

/* Dark night-lights globe alternative to the flat HQ network map.
 * Same data, same selection model: the parent owns `selectedId` and the
 * detail panel; this component only renders points/arcs and reports clicks.
 * Loaded via next/dynamic (ssr:false) from HQNetworkMap so three.js costs
 * nothing until the merchant picks Globe. No WebGL -> plain fallback text
 * (the parent keeps the Map toggle right there). */

import { useEffect, useMemo, useRef, useState } from "react";
import Globe from "react-globe.gl";
import type { GlobeMethods } from "react-globe.gl";

import { HQ, globeArcAltitude, globeFocus, initials, ratingRim, type Point } from "@/lib/location-network";

export interface GlobePointInput {
  id: string;
  name: string;
  lat: number;
  lng: number;
  rating?: number | null;
  verified: boolean;
}

export interface GlobeFocusRequest extends Point {
  /** Bumped by the parent so re-clicking "zoom" on the same branch re-flies. */
  nonce: number;
}

const HQ_ID = "__sayvors_hq__";
const HEIGHT = 440;
/* Verified legs read cyan, unverified amber (matches the reference image);
 * the colour encodes verification, which the parent also states in text. */
const ARC_VERIFIED = "#22D3EE";
const ARC_UNVERIFIED = "#FBBF24";
const HQ_COLOR = "#FF6E85"; // brand coral, dark-mode value — legible on night texture

function escapeHtml(value: string): string {
  return value
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function webglAvailable(): boolean {
  try {
    const canvas = document.createElement("canvas");
    return Boolean(canvas.getContext("webgl2") || canvas.getContext("webgl"));
  } catch {
    return false;
  }
}

export default function LocationsGlobe({
  points,
  selectedId,
  focusRequest,
  unavailableLabel,
  hqLabel,
  onSelect,
}: {
  points: GlobePointInput[];
  selectedId: string | null;
  focusRequest: GlobeFocusRequest | null;
  unavailableLabel: string;
  hqLabel: string;
  onSelect: (id: string) => void;
}) {
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const globeRef = useRef<GlobeMethods | undefined>(undefined);
  const interactedRef = useRef(false);
  const [width, setWidth] = useState(0);
  const [ready, setReady] = useState(false);
  /* Lazy initialisers: this component only mounts client-side (ssr:false
   * dynamic import), so window/document exist at first render. */
  const [supported] = useState<boolean>(() => webglAvailable());
  const [reducedMotion, setReducedMotion] = useState<boolean>(
    () => typeof window !== "undefined" && window.matchMedia("(prefers-reduced-motion: reduce)").matches,
  );

  useEffect(() => {
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    const onChange = (event: MediaQueryListEvent) => setReducedMotion(event.matches);
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);

  useEffect(() => {
    const el = wrapRef.current;
    if (!el) return;
    const observer = new ResizeObserver(() => setWidth(el.clientWidth));
    observer.observe(el);
    setWidth(el.clientWidth);
    return () => observer.disconnect();
  }, []);

  const allPoints = useMemo<Point[]>(() => [HQ, ...points.map((p) => ({ lat: p.lat, lng: p.lng }))], [points]);
  const focus = useMemo(() => globeFocus(allPoints), [allPoints]);

  /* Branch points + a distinct HQ point. Accessors below read these fields. */
  const globePoints = useMemo(
    () => [
      { id: HQ_ID, name: hqLabel, lat: HQ.lat, lng: HQ.lng, color: HQ_COLOR, radius: 0.85, isHq: true },
      ...points.map((p) => ({
        id: p.id,
        name: p.name,
        lat: p.lat,
        lng: p.lng,
        color: ratingRim(p.rating),
        radius: p.id === selectedId ? 0.75 : 0.5,
        isHq: false,
      })),
    ],
    [points, selectedId, hqLabel],
  );

  const arcs = useMemo(
    () =>
      points.map((p) => ({
        id: p.id,
        startLat: HQ.lat,
        startLng: HQ.lng,
        endLat: p.lat,
        endLng: p.lng,
        altitude: globeArcAltitude(HQ, p),
        color: p.verified ? ARC_VERIFIED : ARC_UNVERIFIED,
      })),
    [points],
  );

  /* Initial camera + controls: gentle auto-rotate until the user drags,
   * selects a branch, or has reduced motion on. Zoom is bounded so the
   * globe cannot be lost inside itself. */
  const handleReady = () => {
    const globe = globeRef.current;
    if (!globe) return;
    globe.pointOfView(focus, 0);
    const controls = globe.controls();
    controls.autoRotate = !reducedMotion;
    controls.autoRotateSpeed = 0.55;
    controls.enablePan = false;
    controls.minDistance = 130;
    controls.maxDistance = 420;
    controls.addEventListener("start", () => {
      interactedRef.current = true;
      controls.autoRotate = false;
    });
    setReady(true);
  };

  /* Selecting a branch (globe click, list click) flies there and stops the
   * spin; clearing the selection resumes it unless the user took over. */
  useEffect(() => {
    const globe = globeRef.current;
    if (!globe || !ready) return;
    const controls = globe.controls();
    controls.autoRotate = !selectedId && !reducedMotion && !interactedRef.current;
  }, [selectedId, reducedMotion, ready]);

  useEffect(() => {
    const globe = globeRef.current;
    if (!globe || !ready || !focusRequest) return;
    globe.controls().autoRotate = false;
    globe.pointOfView({ lat: focusRequest.lat, lng: focusRequest.lng, altitude: 1.35 }, 900);
  }, [focusRequest, ready]);

  if (supported === false) {
    return (
      <div className="flex h-[440px] items-center justify-center bg-[#14101F] p-6 text-center">
        <p className="text-[12px] text-fog/70">{unavailableLabel}</p>
      </div>
    );
  }

  return (
    <div ref={wrapRef} className="relative w-full overflow-hidden bg-[#14101F]" style={{ height: HEIGHT }}>
      {width > 0 ? (
        <Globe
          ref={globeRef}
          width={width}
          height={HEIGHT}
          globeImageUrl="/globe/earth-night.jpg"
          backgroundColor="rgba(0,0,0,0)"
          atmosphereColor="#6B3FB5"
          atmosphereAltitude={0.22}
          showAtmosphere
          pointsData={globePoints}
          pointLat="lat"
          pointLng="lng"
          pointColor="color"
          pointRadius="radius"
          pointAltitude={0.012}
          pointResolution={12}
          pointsMerge={false}
          pointLabel={(d: object) => {
            const p = d as { name?: string };
            return `<div style="font:600 12px system-ui;color:#fff">${escapeHtml(p.name ?? "")}</div>`;
          }}
          onPointClick={(d: object) => {
            const p = d as { id?: string };
            if (p.id && p.id !== HQ_ID) {
              interactedRef.current = true;
              onSelect(p.id);
            }
          }}
          arcsData={arcs}
          arcStartLat="startLat"
          arcStartLng="startLng"
          arcEndLat="endLat"
          arcEndLng="endLng"
          arcColor="color"
          arcAltitude="altitude"
          arcStroke={0.35}
          arcCurveResolution={48}
          arcDashLength={reducedMotion ? 1 : 0.55}
          arcDashGap={reducedMotion ? 0 : 0.45}
          arcDashAnimateTime={reducedMotion ? 0 : 2200}
          labelsData={globePoints}
          labelLat="lat"
          labelLng="lng"
          labelText={(d: object) => {
            const p = d as { name?: string; isHq?: boolean };
            return p.isHq ? "HQ" : initials(p.name ?? "");
          }}
          labelColor="#FFFFFF"
          labelSize={1.15}
          labelAltitude={0.02}
          labelIncludeDot={false}
          onLabelClick={(d: object) => {
            const p = d as { id?: string };
            if (p.id && p.id !== HQ_ID) {
              interactedRef.current = true;
              onSelect(p.id);
            }
          }}
          ringsData={[{ lat: HQ.lat, lng: HQ.lng }]}
          ringColor={() => (t: number) => `rgba(255,110,133,${1 - t})`}
          ringMaxRadius={4}
          ringPropagationSpeed={1.4}
          ringRepeatPeriod={1800}
          onGlobeReady={handleReady}
        />
      ) : null}
      {!ready ? (
        <div aria-hidden className="absolute inset-0 animate-pulse bg-[#14101F]" />
      ) : null}
    </div>
  );
}
