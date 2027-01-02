import { describe, expect, it } from "vitest";
import { toRiyadhHours } from "./riyadh-hours";

describe("toRiyadhHours", () => {
  it("shifts UTC buckets forward by three hours (Riyadh UTC+3)", () => {
    const utc = new Array<number>(24).fill(0);
    utc[0] = 5; // 00:00 UTC = 03:00 Riyadh
    utc[20] = 7; // 20:00 UTC = 23:00 Riyadh
    const local = toRiyadhHours(utc);
    expect(local).toHaveLength(24);
    expect(local[3]).toBe(5);
    expect(local[23]).toBe(7);
    expect(local.reduce((a, b) => a + b, 0)).toBe(12);
  });

  it("wraps late UTC hours into the next Riyadh morning", () => {
    const utc = new Array<number>(24).fill(0);
    utc[22] = 2; // 22:00 UTC = 01:00 Riyadh
    utc[23] = 3; // 23:00 UTC = 02:00 Riyadh
    const local = toRiyadhHours(utc);
    expect(local[1]).toBe(2);
    expect(local[2]).toBe(3);
    expect(local[22]).toBe(0);
    expect(local[23]).toBe(0);
  });
});
