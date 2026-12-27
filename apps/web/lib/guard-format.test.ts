import { describe, expect, it } from "vitest";

import {
  classifyScanError,
  formatGuardValue,
  guardValueCanonical,
  summarizeScanError,
} from "./guard-format";

describe("guard value formatting", () => {
  it("formats regular hours as readable weekday groups", () => {
    const hours = JSON.stringify({
      Monday: { open: "09:00", close: "17:00", closed: false, all_day: false },
      Tuesday: { open: "09:00", close: "17:00", closed: false, all_day: false },
      Wednesday: { open: "00:00", close: "24:00", closed: false, all_day: true },
      Thursday: { open: "", close: "", closed: true, all_day: false },
    });
    expect(formatGuardValue("regular_hours", hours, "en")).toBe(
      "Mon–Tue: 09:00–17:00 · Wed: Open 24 hours · Thu: Closed",
    );
  });

  it("formats attributes, lists, special hours and empty values", () => {
    expect(
      formatGuardValue(
        "attributes",
        '{"url_instagram":"https://instagram.com/store"}',
        "en",
      ),
    ).toBe("Instagram: https://instagram.com/store");
    expect(formatGuardValue("services", '["Delivery","Wi-Fi"]', "en")).toBe(
      "Delivery, Wi-Fi",
    );
    expect(
      formatGuardValue(
        "special_hours",
        '[{"date":"2026-12-31","hours":"10:00–14:00","reason":"New Year"}]',
        "en",
      ),
    ).toContain("New Year");
    expect(formatGuardValue("description", "   ", "en")).toBe("");
    expect(formatGuardValue("description", null, "en")).toBe("");
  });

  it("compares structured values independent of key order", () => {
    expect(
      guardValueCanonical({ b: 1, a: { y: 2, x: 1 } }),
    ).toBe(guardValueCanonical({ a: { x: 1, y: 2 }, b: 1 }));
  });
});

describe("scan error summaries", () => {
  it("classifies connection drops and timeouts", () => {
    expect(
      classifyScanError("(asyncpg.exceptions.InterfaceError) connection is closed"),
    ).toBe("db_closed");
    expect(classifyScanError("Places request timed out")).toBe("timeout");
    expect(classifyScanError("some other failure")).toBe("other");
  });

  it("removes SQL detail and truncates long errors", () => {
    const raw = `(sqlalchemy.exc.InterfaceError) connection is closed [SQL: SELECT * FROM x] [parameters: ()]`;
    expect(summarizeScanError(raw)).toBe("connection is closed");
    const long = "x".repeat(400);
    expect(summarizeScanError(long)).toHaveLength(178);
    expect(summarizeScanError(long).endsWith("…")).toBe(true);
  });
});
