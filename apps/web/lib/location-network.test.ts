import { describe, expect, it } from "vitest";

import { HQ, arcPath, coordsFromLink, initials, positionFor } from "./location-network";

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

  it("uses exact link coordinates before city fallbacks", () => {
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

  it("keeps unknown addresses near HQ instead of dropping them", () => {
    const result = positionFor({ address: "Somewhere, Saudi Arabia" }, 2);
    const angle = (2 * 137.5 * Math.PI) / 180;
    expect(result.point.lat).toBeCloseTo(HQ.lat + Math.sin(angle) * 0.035, 3);
    expect(result.approximate).toBe(true);
  });

  it("uses distinguishing initials for branch markers", () => {
    expect(initials("Sayvors Company Branch-Al Malqa")).toBe("AM");
    expect(initials("Sayvors Company Branch-Makkah")).toBe("M");
    expect(initials("Sayvors Company Damam Branch")).toBe("D");
  });

  it("draws an arc that starts at HQ and ends at the branch", () => {
    const target = { lat: 21.4225, lng: 39.8262 };
    const points = arcPath(HQ, target, 0);
    expect(points).toHaveLength(25);
    expect(points[0]).toEqual(HQ);
    expect(points[24]).toEqual(target);
    expect(points.some((p) => p.lat !== HQ.lat && p.lng !== HQ.lng)).toBe(true);
  });
});
