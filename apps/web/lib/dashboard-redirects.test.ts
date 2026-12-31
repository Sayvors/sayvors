import { describe, expect, it } from "vitest";
import { dashboardRedirect } from "./dashboard-redirects";

describe("dashboardRedirect legacy URL mapping", () => {
  it("maps reviews and filters to Customers Inbox while preserving legacy tab", () => {
    expect(dashboardRedirect("/dashboard/reviews", "?tab=need_approval")).toBe(
      "/dashboard/customers?tab=inbox&view=reviews&reviews_tab=need_approval",
    );
    expect(dashboardRedirect("/dashboard/reviews")).toBe(
      "/dashboard/customers?tab=inbox&view=reviews",
    );
  });

  it("maps work queues to Customers Inbox views", () => {
    expect(dashboardRedirect("/dashboard/tickets", "?status=open")).toBe(
      "/dashboard/customers?status=open&tab=inbox&view=tickets",
    );
    expect(dashboardRedirect("/dashboard/approvals")).toBe(
      "/dashboard/customers?tab=inbox&view=approvals&approval=needs-approval",
    );
    expect(dashboardRedirect("/dashboard/outbox", "?tab=posted")).toBe(
      "/dashboard/customers?tab=inbox&view=outbox&outbox_tab=posted",
    );
    expect(dashboardRedirect("/dashboard/customer-feedback")).toBe(
      "/dashboard/customers?tab=inbox&view=customer-feedback",
    );
    expect(dashboardRedirect("/dashboard/leads")).toBe(
      "/dashboard/customers?tab=inbox&filter=leads",
    );
    expect(dashboardRedirect("/dashboard/leads-archive")).toBe(
      "/dashboard/customers?tab=inbox&filter=leads&archived=1",
    );
    expect(dashboardRedirect("/dashboard/issues")).toBe(
      "/dashboard/customers?tab=inbox&view=tickets",
    );
    expect(dashboardRedirect("/dashboard/reviews/issues")).toBe(
      "/dashboard/customers?tab=inbox&view=tickets",
    );
  });

  it("maps locations tabs into Branches profile sections", () => {
    expect(dashboardRedirect("/dashboard/locations", "?tab=hours&location=b1")).toBe(
      "/dashboard/branches?location=b1&tab=allBranches&section=hours",
    );
    expect(dashboardRedirect("/dashboard/services")).toBe(
      "/dashboard/branches?tab=allBranches&view=services",
    );
    expect(dashboardRedirect("/dashboard/locations/new")).toBe(
      "/dashboard/branches/new",
    );
  });

  it("maps guard, brand, verification and detail routes into Protection/Settings", () => {
    expect(dashboardRedirect("/dashboard/guard")).toBe(
      "/dashboard/protection?tab=alertsCases",
    );
    expect(dashboardRedirect("/dashboard/guard", "?tab=brand")).toBe(
      "/dashboard/protection?tab=scanningMonitoring&view=brand",
    );
    expect(dashboardRedirect("/dashboard/guard/locations/ch-1")).toBe(
      "/dashboard/protection?tab=branchChanges&branch=ch-1",
    );
    expect(dashboardRedirect("/dashboard/guard/scans/scan-1")).toBe(
      "/dashboard/protection?tab=scanningMonitoring&scan=scan-1",
    );
    expect(dashboardRedirect("/dashboard/guard/alerts/alert-1/report-guide")).toBe(
      "/dashboard/protection?tab=alertsCases&alert=alert-1&view=report-guide",
    );
    expect(dashboardRedirect("/dashboard/verification")).toBe(
      "/dashboard/settings?tab=connections&view=verification",
    );
  });

  it("maps analytics, benchmark, rank and posts into Growth", () => {
    expect(dashboardRedirect("/dashboard/analytics", "?tab=insights")).toBe(
      "/dashboard/growth?tab=performance&view=insights",
    );
    expect(dashboardRedirect("/dashboard/analytics", "?tab=staff")).toBe(
      "/dashboard/reports?tab=monthlyReport&section=employee-mentions",
    );
    expect(dashboardRedirect("/dashboard/analytics/staff/emp-1")).toBe(
      "/dashboard/reports?tab=monthlyReport&section=employee-mentions&staff=emp-1",
    );
    expect(dashboardRedirect("/dashboard/benchmark", "?foo=1")).toBe(
      "/dashboard/growth?foo=1&tab=visibility&view=benchmark",
    );
    expect(dashboardRedirect("/dashboard/benchmark/compare", "?main=saved:1")).toBe(
      "/dashboard/growth?main=saved%3A1&tab=visibility&view=compare",
    );
    expect(dashboardRedirect("/dashboard/benchmark/abc")).toBe(
      "/dashboard/growth?tab=visibility&view=compare&main=saved%3Aabc",
    );
    expect(dashboardRedirect("/dashboard/local-rank")).toBe(
      "/dashboard/growth?tab=visibility&view=rank-grid",
    );
    expect(dashboardRedirect("/dashboard/posts-media", "?tab=google")).toBe(
      "/dashboard/growth?tab=content&view=google",
    );
    expect(dashboardRedirect("/dashboard/posts")).toBe(
      "/dashboard/growth?tab=content&view=posts",
    );
  });

  it("maps old settings, knowledge, billing and channels into Settings", () => {
    expect(dashboardRedirect("/dashboard/settings", "?tab=google")).toBe(
      "/dashboard/settings?tab=connections&view=google",
    );
    expect(dashboardRedirect("/dashboard/settings", "?tab=leads")).toBe(
      "/dashboard/settings?tab=aiAutomations&view=lead-automation",
    );
    expect(dashboardRedirect("/dashboard/settings", "?tab=accountTeam")).toBeNull();
    // The canonical Connections tab must not redirect (it used to bounce to
    // itself with view=api and loop forever).
    expect(dashboardRedirect("/dashboard/settings", "?tab=connections")).toBeNull();
    expect(
      dashboardRedirect("/dashboard/settings", "?tab=connections&view=verification"),
    ).toBeNull();
    expect(
      dashboardRedirect("/dashboard/settings", "?tab=connections&channel=foodics"),
    ).toBeNull();
    expect(dashboardRedirect("/dashboard/settings", "?tab=google")).toBe(
      "/dashboard/settings?tab=connections&view=google",
    );
    // The /dashboard/channels redirect target itself must be stable.
    const channelsTarget = dashboardRedirect("/dashboard/channels")!;
    expect(channelsTarget).toBe("/dashboard/settings?tab=connections");
    const targetQuery = channelsTarget.slice(channelsTarget.indexOf("?"));
    expect(dashboardRedirect("/dashboard/settings", targetQuery)).toBeNull();
    expect(dashboardRedirect("/dashboard/memory")).toBe(
      "/dashboard/settings?tab=aiAutomations&view=memory",
    );
    expect(dashboardRedirect("/dashboard/databank/new")).toBe(
      "/dashboard/settings?tab=aiAutomations&view=databank-new",
    );
    expect(dashboardRedirect("/dashboard/plans")).toBe(
      "/dashboard/settings?tab=planBilling&view=plans",
    );
    expect(dashboardRedirect("/dashboard/channels")).toBe(
      "/dashboard/settings?tab=connections",
    );
    expect(dashboardRedirect("/dashboard/channels/whatsapp/templates")).toBe(
      "/dashboard/settings?tab=connections&channel=whatsapp&view=templates",
    );
    expect(dashboardRedirect("/dashboard/channels/instagram")).toBe(
      "/dashboard/settings?tab=connections&channel=instagram",
    );
    expect(dashboardRedirect("/dashboard/channels/foodics/settings")).toBe(
      "/dashboard/settings?tab=connections&channel=foodics&view=settings",
    );
  });

  it("splits Foodics tabs across Growth and Settings without deleting the hub", () => {
    expect(dashboardRedirect("/dashboard/channels/foodics")).toBe(
      "/dashboard/settings?tab=connections&channel=foodics&view=settings",
    );
    expect(dashboardRedirect("/dashboard/channels/foodics", "?tab=overview")).toBe(
      "/dashboard/growth?tab=performance&view=foodics",
    );
    expect(dashboardRedirect("/dashboard/channels/foodics", "?tab=products")).toBe(
      "/dashboard/growth?tab=content&view=foodics",
    );
    expect(dashboardRedirect("/dashboard/channels/foodics", "?tab=menu")).toBe(
      "/dashboard/growth?tab=content&view=foodics",
    );
    expect(dashboardRedirect("/dashboard/channels/foodics", "?tab=branches&foo=1")).toBe(
      "/dashboard/settings?foo=1&tab=connections&channel=foodics&view=branches",
    );
    expect(dashboardRedirect("/dashboard/channels/foodics", "?tab=settings")).toBe(
      "/dashboard/settings?tab=connections&channel=foodics&view=settings",
    );
  });

  it("leaves new IA paths alone", () => {
    for (const path of [
      "/dashboard",
      "/dashboard/customers",
      "/dashboard/branches",
      "/dashboard/protection",
      "/dashboard/growth",
      "/dashboard/reports",
      "/dashboard/settings",
      "/dashboard/notifications",
      "/dashboard/help",
    ]) {
      expect(dashboardRedirect(path)).toBeNull();
    }
  });
});
