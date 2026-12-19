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

import { globeArcAltitude, globeFocus, initials, isHttpImageUrl, networkLinks, ratingRim, type Point } from "@/lib/location-network";

export interface GlobePointInput {
  id: string;
  name: string;
  lat: number;
  lng: number;
  rating?: number | null;
  verified: boolean;
  /** Published profile photo; when present the pin shows it instead of initials. */
  logoUrl?: string | null;
}

export interface GlobeFocusRequest extends Point {
  /** Bumped by the parent so re-clicking "zoom" on the same branch re-flies. */
  nonce: number;
}

const HEIGHT = 440;
/* Verified legs read cyan, unverified amber (matches the reference image);
 * the colour encodes verification, which the parent also states in text. */
const ARC_VERIFIED = "#22D3EE";
const ARC_UNVERIFIED = "#FBBF24";

/** "#RRGGBB" -> [r, g, b], for building fading ring colours. */
function hexToRgb(hex: string): [number, number, number] {
  const n = parseInt(hex.slice(1), 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

interface RingDatum {
  lat: number;
  lng: number;
  maxRadius: number;
  period: number;
  speed: number;
  rgb: [number, number, number];
  alpha: number;
}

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
  resetLabel,
  onSelect,
  onReset,
}: {
  points: GlobePointInput[];
  selectedId: string | null;
  focusRequest: GlobeFocusRequest | null;
  unavailableLabel: string;
  resetLabel: string;
  onSelect: (id: string) => void;
  onReset?: () => void;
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
    () =>
      typeof window !== "undefined" &&
      typeof window.matchMedia === "function" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches,
  );

  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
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

  const focus = useMemo(
    () => globeFocus(points.map((p) => ({ lat: p.lat, lng: p.lng }))),
    [points],
  );

  /* Location points. Accessors below read these fields. */
  const globePoints = useMemo(
    () =>
      points.map((p) => ({
        id: p.id,
        name: p.name,
        lat: p.lat,
        lng: p.lng,
        color: ratingRim(p.rating),
        radius: p.id === selectedId ? 0.85 : 0.6,
        logoUrl: p.logoUrl ?? null,
      })),
    [points, selectedId],
  );

  const arcs = useMemo(() => {
    const links = networkLinks(points.map((p) => ({ lat: p.lat, lng: p.lng })));
    return links.map((link) => {
      const start = points[link.from];
      const end = points[link.to];
      return {
        id: `${start.id}->${end.id}`,
        startLat: start.lat,
        startLng: start.lng,
        endLat: end.lat,
        endLng: end.lng,
        altitude: globeArcAltitude(start, end),
        color: start.verified && end.verified ? ARC_VERIFIED : ARC_UNVERIFIED,
      };
    });
  }, [points]);

  /* Labels only for branches without a photo badge (photo dots already
   * identify themselves); the list below names every one. */
  const labelPoints = useMemo(
    () => globePoints.filter((p) => !p.logoUrl),
    [globePoints],
  );

  /* Circular photo badges: one per branch that has a profile photo. HTML
   * elements hide correctly behind the globe (three-globe visibility check). */
  const htmlBadges = useMemo(
    () =>
      points
        .filter((p) => isHttpImageUrl(p.logoUrl))
        .map((p) => ({
          id: p.id,
          lat: p.lat,
          lng: p.lng,
          kind: "branch" as const,
          logoUrl: p.logoUrl as string,
          color: ratingRim(p.rating),
          name: p.name,
        })),
    [points],
  );

  /* The selected branch gets a pulse ring in its rating colour. */
  const rings = useMemo<RingDatum[]>(() => {
    if (reducedMotion) return [];
    const selected = points.find((p) => p.id === selectedId);
    if (!selected) return [];
    return [{
      lat: selected.lat,
      lng: selected.lng,
      maxRadius: 4.5,
      period: 1500,
      speed: 1.3,
      rgb: hexToRgb(ratingRim(selected.rating)) as [number, number, number],
      alpha: 0.95,
    }];
  }, [points, selectedId, reducedMotion]);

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
    /* Left-drag rotates, scroll zooms, right-drag / Ctrl+drag pans along
     * the X/Y screen plane (two-finger on touch). Pan is clamped so the
     * globe can be pushed off-centre but never lost off-screen. */
    controls.enablePan = true;
    controls.screenSpacePanning = true;
    controls.minDistance = 130;
    controls.maxDistance = 420;
    controls.addEventListener("change", () => {
      const len = controls.target.length();
      if (len > 60) controls.target.multiplyScalar(60 / len);
    });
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

  /* Recenter after pan/zoom/rotate: target back to the globe centre and
   * camera back to the network framing; also clears the branch selection. */
  const resetGlobe = () => {
    const globe = globeRef.current;
    if (!globe) return;
    globe.controls().target.set(0, 0, 0);
    globe.pointOfView(focus, 800);
    onReset?.();
  };

  if (supported === false) {
    return (
      <div className="flex h-[440px] items-center justify-center bg-[#14101F] p-6 text-center">
        <p className="text-[12px] text-fog/70">{unavailableLabel}</p>
      </div>
    );
  }

  /* Labels float above the surface or their lower half sinks into the
   * globe mesh; HTML elements are hidden by three-globe when behind it. */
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
          atmosphereAltitude={0.25}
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
            if (p.id) {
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
          arcStroke={0.55}
          arcCurveResolution={64}
          arcDashLength={reducedMotion ? 1 : 0.8}
          arcDashGap={reducedMotion ? 0 : 0.2}
          arcDashAnimateTime={reducedMotion ? 0 : 2600}
          labelsData={labelPoints}
          labelLat="lat"
          labelLng="lng"
          labelText={(d: object) => {
            const p = d as { name?: string };
            return initials(p.name ?? "");
          }}
          labelColor="#FFFFFF"
          labelSize={1.15}
          labelAltitude={0.06}
          labelIncludeDot={false}
          onLabelClick={(d: object) => {
            const p = d as { id?: string };
            if (p.id) {
              interactedRef.current = true;
              onSelect(p.id);
            }
          }}
          htmlElementsData={htmlBadges}
          htmlLat="lat"
          htmlLng="lng"
          htmlAltitude={0.03}
          htmlElement={(d: object) => {
            const badge = d as { logoUrl?: string | null; color?: string; name?: string };
            const el = document.createElement("div");
            el.title = badge.name ?? "";
            el.style.cssText = `width:32px;height:32px;border-radius:999px;background:#fff;box-sizing:border-box;box-shadow:0 4px 14px rgba(0,0,0,.45);border:2px solid ${badge.color ?? "#fff"};overflow:hidden;pointer-events:none`;
            if (badge.logoUrl) {
              el.innerHTML = `<img src="${escapeHtml(badge.logoUrl)}" alt="" style="width:100%;height:100%;object-fit:cover;display:block" />`;
            }
            return el;
          }}
          htmlElementVisibilityModifier={(el: HTMLElement, isVisible: boolean) => {
            el.style.opacity = isVisible ? "1" : "0";
          }}
          ringsData={rings}
          ringColor={(d: object) => {
            const r = d as RingDatum;
            return (t: number) => `rgba(${r.rgb[0]},${r.rgb[1]},${r.rgb[2]},${r.alpha * (1 - t)})`;
          }}
          ringAltitude={0.015}
          ringMaxRadius="maxRadius"
          ringPropagationSpeed="speed"
          ringRepeatPeriod="period"
          onGlobeReady={handleReady}
        />
      ) : null}
      {!ready ? (
        <div aria-hidden className="absolute inset-0 animate-pulse bg-[#14101F]" />
      ) : (
        <button
          type="button"
          onClick={resetGlobe}
          className="absolute bottom-3 right-3 z-10 rounded-full bg-white px-3 py-1.5 text-[11px] font-bold text-ink shadow-[0_2px_8px_rgba(20,16,31,0.35)] focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-deep-violet"
        >
          {resetLabel}
        </button>
      )}
    </div>
  );
}
