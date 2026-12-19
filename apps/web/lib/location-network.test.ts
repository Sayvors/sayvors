import { describe, expect, it } from "vitest";

import {
  FALLBACK_POINT,
  arcPath,
  coordsFromLink,
  globeArcAltitude,
  globeFocus,
  initials,
  isHttpImageUrl,
  networkLinks,
  positionFor,
  ratingRim,
} from "./location-network";

describe("location network coordinates", () => {
  it("parses coordinates from long Google Maps links", () => {
    expect(coordsFromLink("https://www.google.com/maps/@24.78,46.574,17z")).toEqual({
      lat: 24.78,
      lng: 46.574,
    });
    expect(coordsFromLink("https://maps.google.com/?q=21.4225,39.8262")).toEqual({
      lat: 21.4225,
      lng: 39.8262,
    });
    expect(coordsFromLink("https://maps.google.com/maps?cid=123")).toBeNull();
  });

  it("prefers stored location coordinates over link/city fallbacks", () => {
    const result = positionFor(
      {
        address: "Malaz, Riyadh",
        mapsUrl: "https://www.google.com/maps/@25,47,17z",
        latitude: 24.67,
        longitude: 46.74,
      },
      0,
    );
    expect(result).toEqual({ point: { lat: 24.67, lng: 46.74 }, approximate: false });
  });

  it("uses exact link coordinates when stored coordinates are missing", () => {
    const result = positionFor(
      { address: "Malaz, Riyadh", mapsUrl: "https://www.google.com/maps/@25,47,17z" },
      0
    );
    expect(result).toEqual({ point: { lat: 25, lng: 47 }, approximate: false });
  });

  it("falls back to a known city and marks it approximate", () => {
    const result = positionFor({ address: "Azziziya, Makkah, 11432" }, 0);
    expect(result.point.lat).toBeCloseTo(21.4225, 3);
    expect(result.approximate).toBe(true);
  });

  it("keeps unknown addresses visible near the neutral fallback, not a fake HQ", () => {
    const result = positionFor({ address: "Somewhere, Saudi Arabia" }, 2);
    const angle = (2 * 137.5 * Math.PI) / 180;
    expect(result.point.lat).toBeCloseTo(FALLBACK_POINT.lat + Math.sin(angle) * 0.035, 3);
    expect(result.approximate).toBe(true);
  });

  it("uses distinguishing initials for branch markers", () => {
    expect(initials("Sayvors Company Branch-Al Malqa")).toBe("AM");
    expect(initials("Sayvors Company Branch-Makkah")).toBe("M");
    expect(initials("Sayvors Company Damam Branch")).toBe("D");
  });

  it("draws an arc between two locations", () => {
    const start = { lat: 24.78, lng: 46.574 };
    const target = { lat: 21.4225, lng: 39.8262 };
    const points = arcPath(start, target, 0);
    expect(points).toHaveLength(25);
    expect(points[0]).toEqual(start);
    expect(points[24]).toEqual(target);
    expect(points.some((p) => p.lat !== start.lat && p.lng !== start.lng)).toBe(true);
  });

  it("links locations to each other with a minimal spanning tree", () => {
    const points = [
      { lat: 24.78, lng: 46.574 },
      { lat: 24.67, lng: 46.74 },
      { lat: 21.4225, lng: 39.8262 },
    ];
    const links = networkLinks(points);
    expect(links).toHaveLength(2);
    expect(links[0]).toEqual({ from: 0, to: 1 });
    expect(links.some((link) => link.to === 2 || link.from === 2)).toBe(true);
    expect(networkLinks([points[0]])).toEqual([]);
    expect(networkLinks([])).toEqual([]);
  });

  it("bands pin colours by rating, shared by map and globe", () => {
    expect(ratingRim(null)).toBe("#9C94AE");
    expect(ratingRim(undefined)).toBe("#9C94AE");
    expect(ratingRim(4.5)).toBe("#10A96B");
    expect(ratingRim(3.5)).toBe("#F2B95E");
    expect(ratingRim(3.4)).toBe("#C0392B");
  });

  it("keeps globe arcs flat locally and rises them with distance", () => {
    const riyadh = { lat: 24.78, lng: 46.574 };
    const nearby = globeArcAltitude(riyadh, { lat: 24.79, lng: 46.584 });
    const makkah = globeArcAltitude(riyadh, { lat: 21.4225, lng: 39.8262 });
    const newYork = globeArcAltitude(riyadh, { lat: 40.7128, lng: -74.006 });
    expect(nearby).toBeLessThan(0.1);
    expect(makkah).toBeGreaterThan(nearby);
    expect(newYork).toBe(0.32); // capped, never balloons off the sphere
  });

  it("only accepts http(s) URLs as pin images", () => {
    expect(isHttpImageUrl("https://cdn.sayvors.test/profile.jpg")).toBe(true);
    expect(isHttpImageUrl("http://cdn.sayvors.test/profile.jpg")).toBe(true);
    expect(isHttpImageUrl("javascript:alert(1)")).toBe(false);
    expect(isHttpImageUrl("data:image/png;base64,AAAA")).toBe(false);
    expect(isHttpImageUrl("/relative/profile.jpg")).toBe(false);
    expect(isHttpImageUrl("")).toBe(false);
    expect(isHttpImageUrl(null)).toBe(false);
    expect(isHttpImageUrl(undefined)).toBe(false);
  });

  it("frames the globe on the network centroid, pulled back when spread", () => {
    const riyadh = { lat: 24.78, lng: 46.574 };
    const other = { lat: 24.7136, lng: 46.6753 };
    const local = globeFocus([riyadh, other]);
    expect(local.lat).toBeCloseTo((riyadh.lat + other.lat) / 2, 3);
    expect(local.altitude).toBe(0.85);

    const spread = globeFocus([riyadh, { lat: 40.7128, lng: -74.006 }]);
    expect(spread.altitude).toBeGreaterThan(local.altitude);
    expect(spread.altitude).toBeLessThanOrEqual(2.2);
    expect(globeFocus([])).toEqual({ lat: FALLBACK_POINT.lat, lng: FALLBACK_POINT.lng, altitude: 1.6 });
  });
});
