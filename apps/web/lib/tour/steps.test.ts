import { describe, expect, it } from "vitest";

import { GETTING_STARTED_TOUR, PAGE_TOURS, pageTourFor } from "./steps";

describe("tour scripts", () => {
  it("includes verification in the getting-started tour", () => {
    expect(
      GETTING_STARTED_TOUR.some((step) => step.route === "/dashboard/verification"),
    ).toBe(true);
  });

  it("matches the most specific page tour", () => {
    expect(pageTourFor("/dashboard/channels/inbox")?.[0].title).toBe("Inbox");
    expect(pageTourFor("/dashboard/channels")?.[0].title).toBe("Channels");
    expect(pageTourFor("/dashboard/locations/new/customize")?.[0].title).toBe(
      "Create a location",
    );
    expect(pageTourFor("/dashboard/analytics/staff/1")?.[0].title).toBe(
      "Analytics",
    );
  });

  it("returns no tour for help or unknown routes", () => {
    expect(pageTourFor("/dashboard/help")).toBeNull();
    expect(pageTourFor("/dashboard/not-a-page")).toBeNull();
  });

  it("ends every page tour at the page guide", () => {
    for (const steps of Object.values(PAGE_TOURS)) {
      expect(steps.at(-1)?.selector).toBe('[data-tour="page-guide"]');
      expect(steps).toHaveLength(3);
    }
  });
});
