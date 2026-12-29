import { describe, expect, it } from "vitest";

import { DEFAULT_TODAY_TAB, TODAY_TABS, resolveTodayTab } from "./today-tabs";

describe("Today tabs", () => {
  it("defaults to Branch pulse", () => {
    expect(DEFAULT_TODAY_TAB).toBe("branchPulse");
    expect(TODAY_TABS).toEqual(["needsDecision", "branchPulse"]);
  });

  it("resolves current and legacy query aliases", () => {
    expect(resolveTodayTab("branchPulse")).toBe("branchPulse");
    expect(resolveTodayTab("branch-pulse")).toBe("branchPulse");
    expect(resolveTodayTab("needsDecision")).toBe("needsDecision");
    expect(resolveTodayTab("needs-decision")).toBe("needsDecision");
    expect(resolveTodayTab("")).toBeNull();
    expect(resolveTodayTab(null)).toBeNull();
    expect(resolveTodayTab("unknown")).toBeNull();
  });
});
