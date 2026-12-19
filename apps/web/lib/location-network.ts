/** Pure helpers for the connected-location network map.

 * Kept out of the React component so coordinate resolution, link selection
 * and arc maths can be tested without mounting a map. No network calls:
 * Google Maps links sometimes carry coordinates and the backend adds
 * Places-resolved latitude/longitude; otherwise we fall back to city-level
 * positions and label the pin approximate.
 */
export type Point = { lat: number; lng: number };

export interface NetworkPlace {
  address: string;
  mapsUrl?: string | null;
  latitude?: number | null;
  longitude?: number | null;
}

/** Neutral fallback when no address/city match exists and the server could
 * not resolve coordinates. Never pretends to be a specific HQ. */
export const FALLBACK_POINT: Point = { lat: 20, lng: 0 };

function validPoint(
  lat: number | null | undefined,
  lng: number | null | undefined,
): Point | null {
  if (typeof lat !== "number" || typeof lng !== "number") return null;
  if (!Number.isFinite(lat) || !Number.isFinite(lng)) return null;
  if (lat < -90 || lat > 90 || lng < -180 || lng > 180) return null;
  return { lat, lng };
}

const CITIES: { match: RegExp; point: Point }[] = [
  { match: /malqa|al dahnaa/i, point: { lat: 24.78, lng: 46.574 } },
  { match: /malaz/i, point: { lat: 24.668, lng: 46.74 } },
  { match: /makkah|mecca|azziziya/i, point: { lat: 21.4225, lng: 39.8262 } },
  { match: /dammam|damam/i, point: { lat: 26.2361, lng: 50.0393 } },
  { match: /riyadh|riyad/i, point: { lat: 24.7136, lng: 46.6753 } },
  { match: /london/i, point: { lat: 51.5074, lng: -0.1278 } },
  { match: /dubai/i, point: { lat: 25.2048, lng: 55.2708 } },
  { match: /karachi/i, point: { lat: 24.8607, lng: 67.0011 } },
  { match: /lahore/i, point: { lat: 31.5204, lng: 74.3587 } },
  { match: /islamabad/i, point: { lat: 33.6844, lng: 73.0479 } },
  { match: /peshawar/i, point: { lat: 34.0151, lng: 71.5249 } },
  { match: /new york|nyc/i, point: { lat: 40.7128, lng: -74.006 } },
];

/** Google Maps URLs carry coordinates in one of three common shapes. */
export function coordsFromLink(url: string | null | undefined): Point | null {
  if (!url) return null;
  const patterns = [
    /@(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)/,
    /[?&]q=(-?\d+(?:\.\d+)?)[,%]?(-?\d+(?:\.\d+)?)/,
    /!3d(-?\d+(?:\.\d+)?)!4d(-?\d+(?:\.\d+)?)/,
  ];
  for (const pattern of patterns) {
    const match = pattern.exec(url);
    if (!match) continue;
    const lat = Number(match[1]);
    const lng = Number(match[2]);
    if (Number.isFinite(lat) && Number.isFinite(lng)) return { lat, lng };
  }
  return null;
}

/** Marker initials that skip "Sayvors Company Branch", so "Al Malqa" becomes
 * "AM" instead of every branch showing the same "SC". */
export function initials(name: string): string {
  const skip = new Set(["sayvors", "company", "branch"]);
  const words = name
    .split(/\s+/)
    .map((part) => part.replace(/^branch[-_\s]*/i, "").trim())
    .filter((part) => part && !skip.has(part.toLowerCase()));
  if (words.length === 0) return "L";
  return words
    .slice(0, 2)
    .map((part) => part[0]?.toUpperCase() ?? "")
    .join("");
}

export function positionFor(place: NetworkPlace, index: number): { point: Point; approximate: boolean } {
  const stored = validPoint(place.latitude, place.longitude);
  if (stored) return { point: stored, approximate: false };
  const exact = coordsFromLink(place.mapsUrl);
  if (exact) return { point: exact, approximate: false };

  const city = CITIES.find((entry) => entry.match.test(place.address || ""));
  const base = city?.point ?? FALLBACK_POINT;
  // Spread approximate pins around the city/fallback centre so multiple
  // branches in the same city stay individually clickable.
  const angle = (index * 137.5 * Math.PI) / 180;
  const radius = 0.035;
  return {
    point: {
      lat: base.lat + Math.sin(angle) * radius,
      lng: base.lng + Math.cos(angle) * radius,
    },
    approximate: true,
  };
}

/** One calm rating band per pin. No gradients, no extra hues.
 * Shared by the flat map pins and the globe points so both views agree. */
export function ratingRim(rating: number | null | undefined): string {
  if (rating == null) return "#9C94AE";
  if (rating >= 4.5) return "#10A96B";
  if (rating >= 3.5) return "#F2B95E";
  return "#C0392B";
}

/**
 * Pin images come from tenant media storage. Only absolute http(s) URLs are
 * ever used as pin images — anything else (empty, relative, javascript:,
 * data:) falls back to initials, so a hostile or broken media row can never
 * put an arbitrary URL scheme into an <img>.
 */
export function isHttpImageUrl(url: string | null | undefined): url is string {
  if (!url) return false;
  try {
    const parsed = new URL(url);
    return parsed.protocol === "https:" || parsed.protocol === "http:";
  } catch {
    return false;
  }
}

const MAX_ARC_ALTITUDE = 0.32;

/** Great-circle angle between two points, in radians. */
function angularDistance(a: Point, b: Point): number {
  const toRad = (deg: number) => (deg * Math.PI) / 180;
  const dLat = toRad(b.lat - a.lat);
  const dLng = toRad(b.lng - a.lng);
  const h =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(toRad(a.lat)) * Math.cos(toRad(b.lat)) * Math.sin(dLng / 2) ** 2;
  return 2 * Math.asin(Math.min(1, Math.sqrt(h)));
}

/**
 * Globe arc height for a leg between two locations: nearby locations stay
 * almost flat, while an intercontinental leg rises clear of the surface.
 */
export function globeArcAltitude(a: Point, b: Point): number {
  return Math.min(MAX_ARC_ALTITUDE, 0.06 + angularDistance(a, b) * 0.35);
}

/**
 * Where the globe camera should start: the centroid of the network
 * (circular mean for longitude, so the antimeridian cannot flip it),
 * pulled back as the network spreads so every location stays in frame.
 */
export function globeFocus(points: Point[]): { lat: number; lng: number; altitude: number } {
  if (points.length === 0) return { lat: FALLBACK_POINT.lat, lng: FALLBACK_POINT.lng, altitude: 1.6 };
  const lat = points.reduce((sum, p) => sum + p.lat, 0) / points.length;
  const lngMean =
    points.reduce((sum, p) => sum + Math.sin((p.lng * Math.PI) / 180), 0) / points.length;
  const lngCos =
    points.reduce((sum, p) => sum + Math.cos((p.lng * Math.PI) / 180), 0) / points.length;
  let lng = (Math.atan2(lngMean, lngCos) * 180) / Math.PI;
  if (lng <= -180) lng += 360;
  const spread = Math.max(
    ...points.map((p) => Math.hypot(p.lat - lat, p.lng - lng)),
    0,
  );
  const altitude = Math.min(2.2, Math.max(0.85, 0.8 + spread / 60));
  return { lat, lng, altitude };
}

/** Quadratic arc between two locations, bent so lines do not stack. */
export function arcPath(a: Point, b: Point, index: number): Point[] {
  const bend = 0.18 + (index % 3) * 0.04;
  const dx = b.lng - a.lng;
  const dy = b.lat - a.lat;
  const control = {
    lat: (a.lat + b.lat) / 2 - dx * bend,
    lng: (a.lng + b.lng) / 2 + dy * bend,
  };
  return Array.from({ length: 25 }, (_, step) => {
    const t = step / 24;
    const inv = 1 - t;
    return {
      lat: inv * inv * a.lat + 2 * inv * t * control.lat + t * t * b.lat,
      lng: inv * inv * a.lng + 2 * inv * t * control.lng + t * t * b.lng,
    };
  });
}

/**
 * Connect the locations themselves with a minimal spanning tree: one calm
 * arc per new location, always between two tenant branches and never to a
 * hardcoded HQ. Nearby branches connect first; distant cities join the chain.
 */
export function networkLinks(points: Point[]): { from: number; to: number }[] {
  const n = points.length;
  if (n < 2) return [];
  const inTree = new Set<number>([0]);
  const links: { from: number; to: number }[] = [];
  const distance = (a: Point, b: Point) => {
    const dLat = a.lat - b.lat;
    const dLng = (a.lng - b.lng) * Math.cos(((a.lat + b.lat) / 2) * (Math.PI / 180));
    return dLat * dLat + dLng * dLng;
  };
  while (inTree.size < n) {
    let best: { from: number; to: number; d: number } | null = null;
    for (const from of inTree) {
      for (let to = 0; to < n; to += 1) {
        if (inTree.has(to)) continue;
        const d = distance(points[from], points[to]);
        if (!best || d < best.d) best = { from, to, d };
      }
    }
    if (!best) break;
    links.push({ from: best.from, to: best.to });
    inTree.add(best.to);
  }
  return links;
}
