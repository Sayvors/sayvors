import { describe, expect, it } from "vitest";

import { barValues, chartSlices, metricValue, niceMax } from "./dashboard-charts";

const rows = [
  { id: "1", name: "Makkah", reviews: 10, rating: 4.7 },
  { id: "2", name: "Malaz", reviews: 30, rating: 3.5 },
  { id: "3", name: "Malqa", reviews: 10, rating: 5 },
];

describe("dashboard charts", () => {
  it("rounds chart ceilings to readable values", () => {
    expect(niceMax(0)).toBe(5);
    expect(niceMax(4)).toBe(5);
    expect(niceMax(10)).toBe(10);
    expect(niceMax(22)).toBe(25);
  });

  it("handles null and negative values", () => {
    expect(metricValue({ id: "x", name: "X", reviews: null, rating: null }, "reviews")).toBe(0);
    expect(metricValue({ id: "x", name: "X", reviews: -4, rating: -1 }, "rating")).toBe(0);
  });

  it("computes shares that add up to 100 when there is data", () => {
    const slices = chartSlices(rows, "reviews");
    expect(slices.map((s) => Math.round(s.share))).toEqual([20, 60, 20]);
    expect(slices.reduce((sum, s) => sum + s.share, 0)).toBeCloseTo(100);
    expect(slices[1].color).toBe("#B0338A");
  });

  it("returns zero shares for an empty metric", () => {
    expect(chartSlices(rows, "rating").some((s) => s.share > 0)).toBe(true);
    expect(
      chartSlices(
        [{ id: "x", name: "X", reviews: 0, rating: null }],
        "rating",
      )[0].share,
    ).toBe(0);
  });

  it("builds bar values in row order", () => {
    expect(barValues(rows, "reviews").map((b) => b.value)).toEqual([10, 30, 10]);
  });
});
