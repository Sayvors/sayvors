import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import type { ComponentProps, ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import en from "@/lib/i18n/en";
import type { WorkspaceContext } from "@/lib/permissions";

const state = vi.hoisted(() => ({
  search: "tab=alertsCases",
  ctx: null as WorkspaceContext | null,
  features: undefined as Record<string, boolean> | undefined,
}));
const api = vi.hoisted(() => ({
  openAlertsTotal: 0,
  apiFetch: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(state.search),
}));
vi.mock("next/link", () => ({
  default: ({ href, children, ...props }: ComponentProps<"a">) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));
vi.mock("@/lib/i18n/I18nProvider", () => ({
  useI18n: () => ({ t: en, locale: "en" }),
}));
vi.mock("@/lib/permissions", () => ({
  loadWorkspaceContext: vi.fn(async () => state.ctx),
}));
vi.mock("@/lib/api-billing", () => ({
  getEntitlements: vi.fn(async () => (state.features ? { features: state.features } : null)),
}));
vi.mock("@/lib/api-rag", () => ({ apiFetch: api.apiFetch }));
vi.mock("@/components/LogoLoader", () => ({ default: () => <div data-testid="logo-loader" /> }));
vi.mock("@/components/dashboard/SectionTabs", async () => {
  const actual = await vi.importActual<typeof import("@/components/dashboard/SectionTabs")>(
    "@/components/dashboard/SectionTabs",
  );
  return { default: actual.default };
});
vi.mock("@/components/dashboard/SectionUpgradeCard", async () => {
  const actual = await vi.importActual<typeof import("@/components/dashboard/SectionUpgradeCard")>(
    "@/components/dashboard/SectionUpgradeCard",
  );
  return { default: actual.default };
});
vi.mock("@/components/dashboard/GuardAlertsCases", () => ({
  default: () => <div data-testid="guard-alerts-cases" />,
}));
vi.mock("@/app/dashboard/guard/page", () => ({
  default: (props: {
    embedded?: boolean;
    initialTab?: string;
    initialChannel?: string;
    changesOnly?: boolean;
    infoOnly?: boolean;
    docsOnly?: boolean;
    brandShowAlerts?: boolean;
    brandShowGuide?: boolean;
  }) => (
    <div
      data-testid="guard-page"
      data-embedded={String(Boolean(props.embedded))}
      data-initial-tab={props.initialTab || ""}
      data-initial-channel={props.initialChannel || ""}
      data-changes-only={String(Boolean(props.changesOnly))}
      data-info-only={String(Boolean(props.infoOnly))}
      data-docs-only={String(Boolean(props.docsOnly))}
      data-brand-show-alerts={String(props.brandShowAlerts ?? true)}
      data-brand-show-guide={String(props.brandShowGuide ?? true)}
    />
  ),
}));
vi.mock("@/app/dashboard/guard/locations/[locationId]/page", () => ({
  default: ({ channelId, backHref }: { channelId?: string; backHref?: string }) => (
    <div data-testid="guard-location" data-back={backHref || ""}>
      {channelId}
    </div>
  ),
}));
vi.mock("@/app/dashboard/guard/scans/[scanId]/page", () => ({
  default: ({ scanId }: { scanId?: string }) => <div data-testid="guard-scan">{scanId}</div>,
}));
vi.mock("@/app/dashboard/guard/alerts/[alertId]/report-guide/page", () => ({
  default: ({ alertId }: { alertId?: string }) => <div data-testid="guard-alert-guide">{alertId}</div>,
}));
vi.mock("@/app/dashboard/guard/alerts/[alertId]/page", () => ({
  default: ({ alertId }: { alertId?: string }) => <div data-testid="guard-alert-detail">{alertId}</div>,
}));

import ProtectionPage from "./page";

beforeEach(() => {
  state.search = "tab=alertsCases";
  state.ctx = { is_owner: true, permissions: [], role_name: "Owner", channel_overrides: {} };
  state.features = { guard: true, brand_protection: true };
  api.openAlertsTotal = 0;
  api.apiFetch.mockReset();
  api.apiFetch.mockImplementation(async (url: string) => {
    if (String(url).startsWith("/api/v1/guard/alerts")) {
      return { items: [], total: api.openAlertsTotal };
    }
    return {};
  });
});

afterEach(() => {
  cleanup();
});

describe("Protection IA", () => {
  it("orders tabs Scanning & monitoring, Branch changes, Alerts & cases, Info and dots Alerts when open alerts exist", async () => {
    api.openAlertsTotal = 2;
    state.search = "tab=scanningMonitoring";
    render(<ProtectionPage />);

    const tabs = await screen.findAllByRole("tab");
    expect(
      tabs.map((tab) => tab.textContent?.replace(en.ia.openAlerts, "").trim()),
    ).toEqual([
      en.ia.tabs.scanningMonitoring,
      en.ia.tabs.branchChanges,
      en.ia.tabs.alertsCases,
      en.ia.tabs.info,
    ]);
    const alertsTab = tabs[2];
    await waitFor(() =>
      expect(within(alertsTab).getByTestId("section-tab-dot")).toBeInTheDocument(),
    );
    expect(within(alertsTab).getByText(en.ia.openAlerts)).toBeInTheDocument();
    expect(within(tabs[0]).queryByTestId("section-tab-dot")).not.toBeInTheDocument();
  });

  it("puts the Protection tabs on the right side of the header", async () => {
    state.search = "tab=scanningMonitoring";
    render(<ProtectionPage />);
    const tablist = await screen.findByRole("tablist", {
      name: en.ia.sections.protection,
    });
    expect(tablist.className).toContain("mb-0");
    expect(tablist.parentElement?.className).toContain("sm:flex-none");
    expect(tablist.parentElement?.parentElement?.className).toContain(
      "justify-between",
    );
  });

  it("hides the Alerts dot when there are no open alerts", async () => {
    state.search = "tab=scanningMonitoring";
    render(<ProtectionPage />);
    const tabs = await screen.findAllByRole("tab");
    expect(screen.queryByTestId("section-tab-dot")).not.toBeInTheDocument();
    expect(tabs.map((tab) => tab.textContent)).toEqual([
      en.ia.tabs.scanningMonitoring,
      en.ia.tabs.branchChanges,
      en.ia.tabs.alertsCases,
      en.ia.tabs.info,
    ]);
  });

  it("defaults to Scanning & monitoring", async () => {
    state.search = "";
    render(<ProtectionPage />);
    const guard = await screen.findByTestId("guard-page");
    expect(guard).toHaveAttribute("data-initial-tab", "brand");
    expect(guard).not.toHaveAttribute("data-changes-only", "true");
  });
  it("renders alerts/cases by default as its own alerts list, not the change table", async () => {
    render(<ProtectionPage />);
    expect(await screen.findByTestId("guard-alerts-cases")).toBeInTheDocument();
    expect(screen.queryByTestId("guard-page")).not.toBeInTheDocument();
  });

  it("routes branch-changes deep links to the branch-changes view and a specific branch", async () => {
    state.search = "tab=branchChanges&branch=loc-9";
    const { rerender } = render(<ProtectionPage />);
    const location = await screen.findByTestId("guard-location");
    expect(location).toHaveTextContent("loc-9");
    expect(location).toHaveAttribute("data-back", "/dashboard/protection?tab=branchChanges");

    state.search = "tab=branchChanges";
    rerender(<ProtectionPage />);
    const guard = await screen.findByTestId("guard-page");
    expect(guard).toHaveAttribute("data-initial-tab", "monitoring");
    expect(guard).toHaveAttribute("data-changes-only", "true");
  });

  it("routes scanning/monitoring deep links to scan detail and brand tab", async () => {
    state.search = "tab=scanningMonitoring&scan=scan-1";
    const { rerender } = render(<ProtectionPage />);
    expect(await screen.findByTestId("guard-scan")).toHaveTextContent("scan-1");

    state.search = "tab=scanningMonitoring";
    rerender(<ProtectionPage />);
    const guard = await screen.findByTestId("guard-page");
    expect(guard).toHaveAttribute("data-initial-tab", "brand");
    expect(guard).toHaveAttribute("data-changes-only", "false");
  });

  it("routes alert report-guide deep links", async () => {
    state.search = "tab=alertsCases&alert=a-1&view=report-guide";
    render(<ProtectionPage />);
    expect(await screen.findByTestId("guard-alert-guide")).toHaveTextContent("a-1");
  });

  it("routes alert detail deep links", async () => {
    state.search = "tab=alertsCases&alert=a-1";
    render(<ProtectionPage />);
    expect(await screen.findByTestId("guard-alert-detail")).toHaveTextContent("a-1");
  });

  it("routes the Info tab to the documentation-only view", async () => {
    state.search = "tab=info";
    render(<ProtectionPage />);
    const guard = await screen.findByTestId("guard-page");
    expect(guard).toHaveAttribute("data-docs-only", "true");
    expect(guard).toHaveAttribute("data-info-only", "false");
    expect(guard).toHaveAttribute("data-initial-tab", "monitoring");
    expect(screen.queryByTestId("guard-alerts-cases")).not.toBeInTheDocument();
  });

  it("keeps the Scanning & monitoring tab free of duplicate alerts and docs", async () => {
    state.search = "tab=scanningMonitoring";
    render(<ProtectionPage />);
    const guard = await screen.findByTestId("guard-page");
    expect(guard).toHaveAttribute("data-initial-tab", "brand");
    expect(guard).toHaveAttribute("data-brand-show-alerts", "false");
    expect(guard).toHaveAttribute("data-brand-show-guide", "false");
  });

  it("shows an upgrade card when the protection package is not enabled", async () => {
    state.features = { guard: false, brand_protection: false };
    render(<ProtectionPage />);
    expect(await screen.findByRole("status", { name: en.ia.upgradeTitle })).toBeInTheDocument();
    expect(screen.queryByTestId("guard-page")).not.toBeInTheDocument();
  });

  it("denies staff", async () => {
    state.ctx = { is_owner: false, permissions: ["reviews.view"], role_name: "Agent", channel_overrides: {} };
    render(<ProtectionPage />);
    expect(await screen.findByRole("heading", { name: en.permissions.title })).toBeInTheDocument();
  });
});
