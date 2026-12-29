import { cleanup, render, screen } from "@testing-library/react";
import type { ComponentProps, ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import en from "@/lib/i18n/en";
import type { WorkspaceContext } from "@/lib/permissions";

const state = vi.hoisted(() => ({
  search: "tab=alertsCases",
  ctx: null as WorkspaceContext | null,
  features: undefined as Record<string, boolean> | undefined,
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
vi.mock("@/app/dashboard/guard/page", () => ({
  default: (props: { embedded?: boolean; initialTab?: string; initialChannel?: string; changesOnly?: boolean }) => (
    <div
      data-testid="guard-page"
      data-embedded={String(Boolean(props.embedded))}
      data-initial-tab={props.initialTab || ""}
      data-initial-channel={props.initialChannel || ""}
      data-changes-only={String(Boolean(props.changesOnly))}
    />
  ),
}));
vi.mock("@/app/dashboard/guard/locations/[locationId]/page", () => ({
  default: ({ channelId }: { channelId?: string }) => <div data-testid="guard-location">{channelId}</div>,
}));
vi.mock("@/app/dashboard/guard/scans/[scanId]/page", () => ({
  default: ({ scanId }: { scanId?: string }) => <div data-testid="guard-scan">{scanId}</div>,
}));
vi.mock("@/app/dashboard/guard/alerts/[alertId]/report-guide/page", () => ({
  default: ({ alertId }: { alertId?: string }) => <div data-testid="guard-alert">{alertId}</div>,
}));

import ProtectionPage from "./page";

beforeEach(() => {
  state.search = "tab=alertsCases";
  state.ctx = { is_owner: true, permissions: [], role_name: "Owner", channel_overrides: {} };
  state.features = { guard: true, brand_protection: true };
});

afterEach(() => {
  cleanup();
});

describe("Protection IA", () => {
  it("renders alerts/cases by default as the embedded guard monitoring view", async () => {
    render(<ProtectionPage />);
    const guard = await screen.findByTestId("guard-page");
    expect(guard).toHaveAttribute("data-embedded", "true");
    expect(guard).toHaveAttribute("data-initial-tab", "monitoring");
    expect(guard).toHaveAttribute("data-changes-only", "false");
  });

  it("routes branch-changes deep links to the branch-changes view and a specific branch", async () => {
    state.search = "tab=branchChanges&branch=loc-9";
    const { rerender } = render(<ProtectionPage />);
    expect(await screen.findByTestId("guard-location")).toHaveTextContent("loc-9");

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
    expect(await screen.findByTestId("guard-alert")).toHaveTextContent("a-1");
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
