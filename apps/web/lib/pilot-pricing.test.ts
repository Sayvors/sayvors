import { describe, expect, it } from "vitest";

import {
  PILOT_FEATURES,
  PILOT_SURFACES,
  hasGrantedPilotFeature,
  isPilotFeature,
} from "./pilot-pricing";

describe("Q2 pilot stage policy", () => {
  it("covers all seven pilot surfaces named in Q2", () => {
    expect(Object.keys(PILOT_SURFACES).sort()).toEqual([
      "aiVisibility",
      "leads",
      "rankGrid",
      "reports",
      "reviewRequests",
      "websiteAudit",
      "whatsappSocialInbox",
    ]);
    expect(PILOT_FEATURES.has("reports")).toBe(true);
    expect(PILOT_FEATURES.has("social_inbox")).toBe(true);
    expect(PILOT_FEATURES.has("review_requests")).toBe(true);
    expect(PILOT_FEATURES.has("employee_mentions")).toBe(false);
    expect(isPilotFeature("reports")).toBe(true);
  });

  it("shows the Pilot badge only when granted per account", () => {
    expect(hasGrantedPilotFeature(["reports"], { reports: true })).toBe(true);
    expect(hasGrantedPilotFeature(["reports"], { reports: false })).toBe(false);
    expect(hasGrantedPilotFeature(["reports"], null)).toBe(false);
    expect(hasGrantedPilotFeature(["employee_mentions"], { employee_mentions: true })).toBe(false);
    expect(hasGrantedPilotFeature(["social_inbox"], { social_inbox: true })).toBe(true);
  });
});
