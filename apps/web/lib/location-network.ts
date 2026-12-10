/** Pure helpers for the HQ → connected-location network map.

 * Kept out of the React component so the coordinate fallbacks and arc maths
 * can be tested without mounting a map. No network calls: Google Maps share
 * URLs sometimes carry coordinates, otherwise we fall back to city-level
 * positions and label the pin approximate.
 */
export type Point = { lat: number; lng: number };

export interface NetworkPlace {
  address: string;
  mapsUrl?: string | null;
}

export const HQ: Point = {
  lat: Number(process.env.NEXT_PUBLIC_HQ_LAT) || 24.78,
  lng: Number(process.env.NEXT_PUBLIC_HQ_LNG) || 46.574,
};

const CITIES: { match: RegExp; point: Point }[] = [
  { match: /malqa|al dahnaa/i, point: { lat: 24.78, lng: 46.574 } },
  { match: /malaz/i, point: { lat: 24.668, lng: 46.74 } },
  { match: /makkah|mecca|azziziya/i, point: { lat: 21.4225, lng: 39.8262 } },
  { match: /dammam|damam/i, point: { lat: 26.2361, lng: 50.0393 } },
  { match: /riyadh|riyad/i, point: { lat: 24.7136, lng: 46.6753 } },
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
  const exact = coordsFromLink(place.mapsUrl);
  if (exact) return { point: exact, approximate: false };

  const city = CITIES.find((entry) => entry.match.test(place.address || ""));
  const base = city?.point ?? HQ;
  // Spread city-level fallbacks around the centre so pins stay clickable and
  // the HQ marker is not buried under a branch. Radius ≈3 km: wide enough to
  // separate pins at city zoom, tight enough to still read as one metro area.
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
 * Globe arc height for a leg: a branch a few kilometres from HQ needs an
 * almost flat arc or it would balloon off the sphere, while an
 * intercontinental leg should rise clear of the surface (image 2 look).
 */
export function globeArcAltitude(a: Point, b: Point): number {
  return Math.min(MAX_ARC_ALTITUDE, 0.06 + angularDistance(a, b) * 0.35);
}

/**
 * Where the globe camera should start: the centroid of the network
 * (circular mean for longitude, so the antimeridian cannot flip it),
 * pulled back as the network spreads so every branch stays in frame.
 */
export function globeFocus(points: Point[]): { lat: number; lng: number; altitude: number } {
  if (points.length === 0) return { lat: HQ.lat, lng: HQ.lng, altitude: 1.6 };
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

/** Quadratic arc from HQ to a branch, bent so lines do not stack. */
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
