import { describe, expect, it } from "vitest";

import ar from "@/lib/i18n/ar";
import en from "@/lib/i18n/en";
import type { WorkspaceContext } from "@/lib/permissions";
import {
  DASHBOARD_SECTIONS,
  SETTINGS_TABS,
  dashboardRoleTier,
  featureAllowed,
  isSectionVisible,
  isTabVisible,
  resolveTab,
  roleAtLeast,
  sectionByKey,
  sectionForPath,
  sectionHref,
  visibleDashboardSections,
  visibleTabsFor,
} from "./dashboard-ia";

function ctx(partial: Partial<WorkspaceContext>): WorkspaceContext {
  return {
    is_owner: false,
    permissions: [],
    channel_overrides: {},
    ...partial,
  };
}

describe("dashboard information architecture", () => {
  it("defines exactly the six primary sections in nav order, with three tabs except Protection and Growth", () => {
    expect(DASHBOARD_SECTIONS.map((section) => section.key)).toEqual([
      "today",
      "customers",
      "branches",
      "protection",
      "growth",
      "reports",
    ]);
    expect(DASHBOARD_SECTIONS.map((section) => section.href)).toEqual([
      "/dashboard",
      "/dashboard/customers",
      "/dashboard/branches",
      "/dashboard/protection",
      "/dashboard/growth",
      "/dashboard/reports",
    ]);
    for (const section of DASHBOARD_SECTIONS) {
      // Branches no longer carries its own tabs; the whole page is the branch list.
      if (section.key !== "branches") {
        expect(section.tabs.length).toBeGreaterThan(0);
      }
      // Protection carries a fourth Info tab alongside its three action tabs,
      // and Growth carries Review requests alongside Performance, Visibility and
      // Content; every other section keeps the three-tab cap.
      if (section.key !== "protection" && section.key !== "growth") {
        expect(section.tabs.length).toBeLessThanOrEqual(3);
      }
      expect(new Set(section.tabs.map((tab) => tab.key)).size).toBe(section.tabs.length);
    }
    expect(sectionByKey("customers").tabs.map((tab) => tab.key)).toEqual([
      "inbox",
    ]);
    expect(sectionByKey("growth").tabs.map((tab) => tab.key)).toEqual([
      "performance",
      "reviewRequests",
      "visibility",
      "content",
    ]);
    expect(sectionByKey("protection").tabs.map((tab) => tab.key)).toEqual([
      "scanningMonitoring",
      "branchChanges",
      "alertsCases",
      "info",
    ]);
    expect(SETTINGS_TABS.map((tab) => tab.key)).toEqual([
      "accountTeam",
      "connections",
      "aiAutomations",
      "planBilling",
    ]);
  });

  it("has localized EN and AR labels for every section, tab, subtitle, and feature", () => {
    const allTabs = [...DASHBOARD_SECTIONS.flatMap((s) => s.tabs), ...SETTINGS_TABS];
    for (const section of DASHBOARD_SECTIONS) {
      expect(en.ia.sections[section.key]).toBeTruthy();
      expect(ar.ia.sections[section.key]).toBeTruthy();
      expect(en.ia.subtitles[section.key]).toBeTruthy();
      expect(ar.ia.subtitles[section.key]).toBeTruthy();
    }
    for (const tab of allTabs) {
      expect(en.ia.tabs[tab.key]).toBeTruthy();
      expect(ar.ia.tabs[tab.key]).toBeTruthy();
    }
    for (const key of Object.keys(en.ia.features) as (keyof typeof en.ia.features)[]) {
      expect(ar.ia.features[key]).toBeTruthy();
    }
    for (const key of Object.keys(en.ia.search.keywords) as (keyof typeof en.ia.search.keywords)[]) {
      expect(ar.ia.search.keywords[key]).toBeTruthy();
    }
    expect(ar.ia.sections.protection).toBe("الحماية");
  });

  it("maps roles to staff / manager / owner tiers", () => {
    expect(dashboardRoleTier(undefined)).toBe("owner");
    expect(dashboardRoleTier(null)).toBe("owner");
    expect(dashboardRoleTier(ctx({ is_owner: true }))).toBe("owner");
    expect(dashboardRoleTier(ctx({ role_name: "Owner" }))).toBe("owner");
    expect(dashboardRoleTier(ctx({ role_name: "Admin" }))).toBe("owner");
    expect(dashboardRoleTier(ctx({ permissions: ["team.manage"] }))).toBe("owner");
    expect(dashboardRoleTier(ctx({ permissions: ["billing.manage"] }))).toBe("owner");
    expect(dashboardRoleTier(ctx({ role_name: "Branch Manager" }))).toBe("manager");
    expect(dashboardRoleTier(ctx({ permissions: ["locations.manage"] }))).toBe("manager");
    expect(dashboardRoleTier(ctx({ permissions: ["benchmark.manage"] }))).toBe("manager");
    expect(dashboardRoleTier(ctx({ permissions: ["posts.publish"] }))).toBe("manager");
    expect(dashboardRoleTier(ctx({ role_name: "Agent", permissions: ["reviews.view"] }))).toBe("staff");
    expect(dashboardRoleTier(ctx({ role_name: "Viewer" }))).toBe("staff");
  });

  it("shows Today + Customers to Staff, adds the four manager sections for Managers", () => {
    const features = {
      guard: true,
      brand_protection: true,
      benchmarking: true,
      posts: true,
      media: true,
      reports: true,
      review_requests: true,
    };

    expect(
      visibleDashboardSections("staff", features).map((section) => section.key),
    ).toEqual(["today", "customers"]);
    expect(
      visibleDashboardSections("manager", features).map((section) => section.key),
    ).toEqual(["today", "customers", "branches", "protection", "growth", "reports"]);
    expect(
      visibleDashboardSections("owner", features).map((section) => section.key),
    ).toEqual(["today", "customers", "branches", "protection", "growth", "reports"]);
    expect(roleAtLeast("staff", "staff")).toBe(true);
    expect(roleAtLeast("manager", "manager")).toBe(true);
    expect(roleAtLeast("owner", "manager")).toBe(true);
    expect(roleAtLeast("staff", "manager")).toBe(false);
  });

  it("hides sections when their package features are all disabled", () => {
    const noFeatures = {
      guard: false,
      brand_protection: false,
      reports: false,
    };
    expect(isSectionVisible(sectionByKey("protection"), "owner", noFeatures)).toBe(false);
    expect(isSectionVisible(sectionByKey("reports"), "owner", noFeatures)).toBe(false);
    expect(isSectionVisible(sectionByKey("growth"), "owner", noFeatures)).toBe(true);
    expect(isSectionVisible(sectionByKey("protection"), "owner", { brand_protection: true })).toBe(true);
    expect(isSectionVisible(sectionByKey("protection"), "owner", { guard: true })).toBe(true);
  });

  it("fails open when entitlements are unknown", () => {
    expect(featureAllowed(undefined, ["guard"])).toBe(true);
    expect(featureAllowed(null, ["guard"])).toBe(true);
    expect(featureAllowed(undefined, undefined)).toBe(true);
    expect(isSectionVisible(sectionByKey("protection"), "owner", undefined)).toBe(true);
    expect(isTabVisible({ key: "visibility", features: ["benchmarking"] }, undefined)).toBe(true);
  });

  it("filters tabs by package, including Growth content for integrations-only plans", () => {
    const growth = sectionByKey("growth");
    const onlyPosts = visibleTabsFor(growth, {
      benchmarking: false,
      posts: true,
      media: false,
      integrations_api: false,
    });
    expect(onlyPosts.map((tab) => tab.key)).toEqual(["performance", "content"]);

    const integrationsOnly = visibleTabsFor(growth, {
      benchmarking: false,
      posts: false,
      media: false,
      integrations_api: true,
    });
    expect(integrationsOnly.map((tab) => tab.key)).toEqual(["performance", "content"]);

    const nothing = visibleTabsFor(growth, {
      benchmarking: false,
      posts: false,
      media: false,
      integrations_api: false,
    });
    expect(nothing.map((tab) => tab.key)).toEqual(["performance"]);
  });

  it("resolves tabs with legacy aliases and falls back safely on unknown values", () => {
    const reports = sectionByKey("reports");
    expect(resolveTab(reports.tabs, "monthly", "monthlyReport")).toBe("monthlyReport");
    expect(resolveTab(reports.tabs, "custom", "monthlyReport")).toBe("customReportsExport");
    expect(resolveTab(reports.tabs, "history", "monthlyReport")).toBe("historyScheduling");
    expect(resolveTab(reports.tabs, "unknown", "monthlyReport")).toBe("monthlyReport");
    expect(resolveTab(reports.tabs, null, "monthlyReport")).toBe("monthlyReport");
    expect(resolveTab(reports.tabs, "  export  ", "monthlyReport")).toBe("customReportsExport");

    const growth = sectionByKey("growth");
    expect(resolveTab(growth.tabs, "reviewRequests", "performance")).toBe("reviewRequests");
    expect(resolveTab(growth.tabs, "review-requests", "performance")).toBe("reviewRequests");

    const protection = sectionByKey("protection");
    expect(resolveTab(protection.tabs, "scanning", "alertsCases")).toBe("scanningMonitoring");
    expect(resolveTab(protection.tabs, "branch-changes", "alertsCases")).toBe("branchChanges");
    expect(resolveTab(protection.tabs, "cases", "alertsCases")).toBe("alertsCases");
  });

  it("builds section hrefs with tab and preserves extra query parameters", () => {
    expect(sectionHref("/dashboard")).toBe("/dashboard");
    expect(sectionHref("/dashboard/reports", "monthlyReport")).toBe(
      "/dashboard/reports?tab=monthlyReport",
    );
    expect(
      sectionHref("/dashboard/growth", "content", {
        view: "foodics",
        branch: undefined,
        empty: "",
      }),
    ).toBe("/dashboard/growth?tab=content&view=foodics");
    expect(
      sectionHref("/dashboard/protection", "branchChanges", { branch: "loc 1" }),
    ).toBe("/dashboard/protection?tab=branchChanges&branch=loc+1");
  });

  it("maps old and new paths to their owning section", () => {
    expect(sectionForPath("/dashboard")).toBe("today");
    expect(sectionForPath("/dashboard/")).toBe("today");
    expect(sectionForPath("/dashboard/customers")).toBe("customers");
    expect(sectionForPath("/dashboard/reviews")).toBe("customers");
    expect(sectionForPath("/dashboard/tickets")).toBe("customers");
    expect(sectionForPath("/dashboard/approvals")).toBe("customers");
    expect(sectionForPath("/dashboard/outbox")).toBe("customers");
    expect(sectionForPath("/dashboard/leads")).toBe("customers");
    expect(sectionForPath("/dashboard/channels/inbox")).toBe("customers");
    expect(sectionForPath("/dashboard/branches")).toBe("branches");
    expect(sectionForPath("/dashboard/locations")).toBe("branches");
    expect(sectionForPath("/dashboard/protection")).toBe("protection");
    expect(sectionForPath("/dashboard/guard")).toBe("protection");
    expect(sectionForPath("/dashboard/verification")).toBe("protection");
    expect(sectionForPath("/dashboard/growth")).toBe("growth");
    expect(sectionForPath("/dashboard/analytics")).toBe("growth");
    expect(sectionForPath("/dashboard/benchmark")).toBe("growth");
    expect(sectionForPath("/dashboard/local-rank")).toBe("growth");
    expect(sectionForPath("/dashboard/posts-media")).toBe("growth");
    expect(sectionForPath("/dashboard/channels/foodics")).toBe("growth");
    expect(sectionForPath("/dashboard/reports")).toBe("reports");
    // Legacy issue pages are merged into Customers > Tickets, while
    // `/dashboard/reviews` itself remains the Customers review inbox.
    expect(sectionForPath("/dashboard/reviews/issues")).toBe("customers");
    expect(sectionForPath("/dashboard/issues")).toBe("customers");
    expect(sectionForPath("/dashboard/settings")).toBeNull();
    expect(sectionForPath("/dashboard/channels/whatsapp")).toBeNull();
    expect(sectionForPath("/dashboard/unknown")).toBeNull();
  });
});
