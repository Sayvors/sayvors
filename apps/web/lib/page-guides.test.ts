import { describe, expect, it } from "vitest";

import { PAGE_GUIDES, pageGuideCopy, pageGuideFor } from "./page-guides";

describe("page guides / Help hub mapping", () => {
  it("defines one guide per primary section plus Settings with EN/AR copy", () => {
    expect(PAGE_GUIDES.map((entry) => entry.path)).toEqual([
      "/dashboard",
      "/dashboard/customers",
      "/dashboard/branches",
      "/dashboard/protection",
      "/dashboard/growth",
      "/dashboard/reports",
      "/dashboard/settings",
    ]);
    expect(new Set(PAGE_GUIDES.map((entry) => entry.anchor)).size).toBe(PAGE_GUIDES.length);

    for (const entry of PAGE_GUIDES) {
      expect(pageGuideCopy(entry, "en").title).toBeTruthy();
      expect(pageGuideCopy(entry, "en").body).toBeTruthy();
      expect(pageGuideCopy(entry, "ar").title).toBeTruthy();
      expect(pageGuideCopy(entry, "ar").body).toBeTruthy();
      expect(pageGuideCopy(entry, "ar")).not.toEqual(pageGuideCopy(entry, "en"));
    }
  });

  it("matches section routes by longest prefix and keeps Help as its own page", () => {
    expect(pageGuideFor("/dashboard")?.anchor).toBe("guide-today");
    expect(pageGuideFor("/dashboard/customers")?.anchor).toBe("guide-customers");
    expect(pageGuideFor("/dashboard/branches")?.anchor).toBe("guide-branches");
    expect(pageGuideFor("/dashboard/protection")?.anchor).toBe("guide-protection");
    expect(pageGuideFor("/dashboard/growth")?.anchor).toBe("guide-growth");
    expect(pageGuideFor("/dashboard/reports")?.anchor).toBe("guide-reports");
    expect(pageGuideFor("/dashboard/settings")?.anchor).toBe("guide-settings");

    // Nested routes stay inside their section.
    expect(pageGuideFor("/dashboard/customers/anything")?.anchor).toBe("guide-customers");
    expect(pageGuideFor("/dashboard/settings/connections")?.anchor).toBe("guide-settings");

    // Help has no per-page guide bar / self-guide.
    expect(pageGuideFor("/dashboard/help")).toBeNull();
    expect(pageGuideFor("/dashboard/unknown")).toBeNull();
  });
});
