import { describe, expect, it } from "vitest";

import { connectedMessagingPlatforms } from "./glance-platforms";

describe("connectedMessagingPlatforms", () => {
  it("returns nothing when no messaging channel is connected", () => {
    expect(connectedMessagingPlatforms([])).toEqual([]);
    expect(
      connectedMessagingPlatforms([{ platform: "google_reviews" }]),
    ).toEqual([]);
  });

  it("returns only connected messaging platforms in a stable order", () => {
    expect(
      connectedMessagingPlatforms([
        { platform: "facebook" },
        { platform: "google_reviews" },
        { platform: "instagram" },
        { platform: "facebook" },
      ]),
    ).toEqual(["instagram", "facebook"]);
  });

  it("ignores unknown platforms", () => {
    expect(connectedMessagingPlatforms([{ platform: "telegram" }])).toEqual([]);
  });
});
