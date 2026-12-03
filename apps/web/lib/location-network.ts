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
