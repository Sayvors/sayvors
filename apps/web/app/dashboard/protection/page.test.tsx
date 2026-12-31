import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ComponentProps } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import en from "@/lib/i18n/en";
import type { WorkspaceContext } from "@/lib/permissions";

const state = vi.hoisted(() => ({
  search: "",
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
  state.search = "";
  state.ctx = { is_owner: true, permissions: [], role_name: "Owner", channel_overrides: {} };
  state.features = { guard: true, brand_protection: true };
  api.openAlertsTotal = 0;
  api.apiFetch.mockReset();
  api.apiFetch.mockImplementation(async (url: string) => {
    if (String(url).startsWith("/api/v1/guard/locations")) {
      return {
        total: 3,
        items: [],
        mode: { enabled: true, monitored_locations: 3, total_locations: 3, all_locations_enabled: true },
      };
    }
    if (String(url).startsWith("/api/v1/guard/changes/daily")) {
      return { total: 7, days: 30, items: [] };
    }
    if (String(url).startsWith("/api/v1/guard/alerts?status=OPEN")) {
      return { items: [], total: api.openAlertsTotal };
    }
    if (String(url).startsWith("/api/v1/guard/alerts")) {
      return { items: [], total: 12 };
    }
    if (String(url).startsWith("/api/v1/guard/brand")) {
      return {
        brand: { scan_enabled: true },
        keywords: [{}, {}],
        whitelist: [{}],
        scans: [{ created_at: "2026-12-30T10:00:00Z" }],
        alerts_summary: {
          total: 12,
          open: api.openAlertsTotal,
          open_fake: 1,
          open_tampered: 0,
          open_website: 0,
          open_media: 0,
        },
      };
    }
    return {};
  });
});

afterEach(() => {
  cleanup();
  window.history.replaceState({}, "", "/");
});

describe("Protection IA", () => {
  it("opens on four fact-and-figure cards instead of a tab bar", async () => {
    api.openAlertsTotal = 2;
    render(<ProtectionPage />);

    const grid = await screen.findByLabelText(en.ia.sections.protection);
    const cards = within(grid).getAllByRole("link");
    expect(cards).toHaveLength(4);
    expect(cards.map((card) => card.querySelector("h2")?.textContent)).toEqual([
      en.ia.tabs.scanningMonitoring,
      en.ia.tabs.branchChanges,
      en.ia.tabs.alertsCases,
      en.ia.tabs.info,
    ]);
    expect(screen.queryByRole("tablist")).not.toBeInTheDocument();
    expect(screen.queryByTestId("guard-page")).not.toBeInTheDocument();
    expect(screen.queryByTestId("guard-alerts-cases")).not.toBeInTheDocument();

    // Figures come from real Guard endpoints and never fake a failed read as 0.
    await waitFor(() => expect(within(grid).getByText("7")).toBeInTheDocument());
    expect(within(grid).getAllByText("2").length).toBeGreaterThan(0);
    expect(within(grid).getAllByText("12").length).toBeGreaterThan(0);
    expect(within(grid).getAllByText("3/3").length).toBeGreaterThan(0);
    await waitFor(() =>
      expect(within(grid).getByText(en.ia.protectionCards.scanningActive)).toBeInTheDocument(),
    );
    const alertsCard = cards[2];
    await waitFor(() =>
      expect(within(alertsCard).getByTestId("section-tab-dot")).toBeInTheDocument(),
    );
    expect(within(alertsCard).getAllByText(en.ia.openAlerts).length).toBeGreaterThan(0);
  });

  it("shows an em dash instead of 0 when a Guard endpoint fails", async () => {
    api.apiFetch.mockRejectedValue(new Error("upstream down"));
    render(<ProtectionPage />);
    const grid = await screen.findByLabelText(en.ia.sections.protection);
    await waitFor(() =>
      expect(within(grid).getAllByText("—").length).toBeGreaterThan(0),
    );
    expect(screen.queryByText("0")).not.toBeInTheDocument();
  });

  it("opens the matching internal component when a card is clicked, and returns to the cards", async () => {
    render(<ProtectionPage />);
    const grid = await screen.findByLabelText(en.ia.sections.protection);
    const scanning = within(grid).getByRole("link", {
      name: new RegExp(en.ia.tabs.scanningMonitoring),
    });
    expect(scanning).toHaveAttribute("href", "/dashboard/protection?tab=scanningMonitoring");
    fireEvent.click(scanning);
    const guard = await screen.findByTestId("guard-page");
    expect(guard).toHaveAttribute("data-initial-tab", "brand");
    expect(guard).toHaveAttribute("data-brand-show-alerts", "false");
    expect(screen.queryByLabelText(en.ia.sections.protection)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: en.ia.protectionCards.back }));
    expect(await screen.findByLabelText(en.ia.sections.protection)).toBeInTheDocument();

    const alerts = screen.getByRole("link", {
      name: new RegExp(en.ia.tabs.alertsCases),
    });
    fireEvent.click(alerts);
    expect(await screen.findByTestId("guard-alerts-cases")).toBeInTheDocument();
  });

  it("hides the Alerts dot when there are no open alerts", async () => {
    render(<ProtectionPage />);
    const grid = await screen.findByLabelText(en.ia.sections.protection);
    await waitFor(() => expect(within(grid).getByText("7")).toBeInTheDocument());
    expect(within(grid).queryByTestId("section-tab-dot")).not.toBeInTheDocument();
  });

  it("defaults to Scanning & monitoring on a deep link with no tab", async () => {
    state.search = "";
    render(<ProtectionPage />);
    expect(await screen.findByLabelText(en.ia.sections.protection)).toBeInTheDocument();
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

  it("returns to the four cards from a deep-linked internal view", async () => {
    state.search = "tab=alertsCases";
    render(<ProtectionPage />);
    expect(await screen.findByTestId("guard-alerts-cases")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: en.ia.protectionCards.back }));
    expect(await screen.findByLabelText(en.ia.sections.protection)).toBeInTheDocument();
    expect(screen.queryByTestId("guard-alerts-cases")).not.toBeInTheDocument();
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

  it("shows an upgrade card when a deep-linked protection tab is not enabled", async () => {
    state.features = { guard: false, brand_protection: false };
    state.search = "tab=alertsCases";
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
