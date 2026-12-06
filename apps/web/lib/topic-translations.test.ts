import { describe, expect, it } from "vitest";

import { topicLabelWithArabic } from "./topic-translations";

describe("topicLabelWithArabic", () => {
  it("appends the Arabic gloss in the Arabic interface", () => {
    expect(topicLabelWithArabic("Parking", "ar")).toBe("Parking (موقف سيارات)");
    expect(topicLabelWithArabic("Staff behavior", "ar-SA")).toBe(
      "Staff behavior (سلوك الموظفين)",
    );
  });

  it("keeps the English keyword in the English interface", () => {
    expect(topicLabelWithArabic("Parking", "en")).toBe("Parking");
  });

  it("falls back to the English keyword when no translation exists", () => {
    expect(topicLabelWithArabic("Some brand-new topic", "ar")).toBe(
      "Some brand-new topic",
    );
  });

  it("matches despite surrounding whitespace", () => {
    expect(topicLabelWithArabic("  Parking ", "ar")).toBe("Parking (موقف سيارات)");
  });

  it("prefers an AI label over the static fallback", () => {
    expect(
      topicLabelWithArabic("Parking", "ar", { Parking: "ركن السيارة" }),
    ).toBe("Parking (ركن السيارة)");
  });

  it("still renders an AI-only label for a topic missing from the map", () => {
    expect(
      topicLabelWithArabic("Brand new topic", "ar", { "Brand new topic": "موضوع جديد" }),
    ).toBe("Brand new topic (موضوع جديد)");
  });
});
