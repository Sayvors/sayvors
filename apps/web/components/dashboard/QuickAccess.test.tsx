import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";

vi.mock("@/lib/i18n/I18nProvider", async () => {
  const en = await vi.importActual<typeof import("@/lib/i18n/en")>("@/lib/i18n/en");
  return {
    useI18n: () => ({ locale: "en", dir: "ltr", t: en.default }),
  };
});

import QuickAccess from "./QuickAccess";

describe("QuickAccess", () => {
  it("links every daily destination", () => {
    render(<QuickAccess />);

    const expected: [string, string][] = [
      ["Verification", "/dashboard/verification"],
      ["Team", "/dashboard/team"],
      ["Settings", "/dashboard/settings"],
      ["Channels", "/dashboard/channels"],
      ["Billing", "/dashboard/billing"],
      ["Locations", "/dashboard/locations"],
    ];
    for (const [label, href] of expected) {
      expect(screen.getByRole("link", { name: label })).toHaveAttribute("href", href);
    }
  });
});
