import { describe, expect, it } from "vitest";

import en from "@/lib/i18n/en";
import { METHOD_META, PLATFORM_METHODS } from "./types";

describe("publish format registry", () => {
  it("every offered format has a label, hint and i18n copy", () => {
    const methods = en.publish.methods as Record<string, { label: string; hint: string }>;
    for (const [platform, list] of Object.entries(PLATFORM_METHODS)) {
      for (const method of list) {
        expect(
          METHOD_META[method as keyof typeof METHOD_META],
          `${platform}/${method} METHOD_META`,
        ).toBeTruthy();
        expect(methods[method], `${platform}/${method} i18n`).toBeTruthy();
      }
    }
  });

  it("offers only what the adapters actually implement", () => {
    // Reels need async container polling; IG has no profile/banner write API.
    expect(PLATFORM_METHODS.facebook).toEqual(["post", "story", "profile", "banner"]);
    expect(PLATFORM_METHODS.instagram).toEqual(["post", "story"]);
    expect(PLATFORM_METHODS.whatsapp).toEqual(["status", "profile"]);
  });
});
