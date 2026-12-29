import { cleanup, render, screen } from "@testing-library/react";
import type { ComponentProps, ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import en from "@/lib/i18n/en";
import type { WorkspaceContext } from "@/lib/permissions";

const state = vi.hoisted(() => ({
  search: "tab=performance",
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
vi.mock("@/components/billing/PlanGate", () => ({
  default: ({ children }: { children?: ReactNode }) => <div data-testid="plan-gate">{children}</div>,
}));
vi.mock("@/components/analytics/OverviewPanel", () => ({ default: () => <div data-testid="overview-panel" /> }));
vi.mock("@/components/analytics/InsightsPanel", () => ({ default: () => <div data-testid="insights-panel" /> }));
vi.mock("@/components/analytics/GrowthPanel", () => ({ default: () => <div data-testid="growth-panel" /> }));
vi.mock("@/app/dashboard/benchmark/page", () => ({ default: () => <div data-testid="benchmark-page" /> }));
vi.mock("@/app/dashboard/benchmark/compare/page", () => ({ default: () => <div data-testid="benchmark-compare-page" /> }));
vi.mock("@/app/dashboard/local-rank/page", () => ({ default: () => <div data-testid="local-rank-page" /> }));
vi.mock("@/app/dashboard/posts-media/page", () => ({ default: () => <div data-testid="posts-media-page" /> }));
vi.mock("@/components/integrations/FoodicsAnalytics", () => ({ default: () => <div data-testid="foodics-analytics" /> }));

import GrowthPage from "./page";

beforeEach(() => {
  state.search = "tab=performance";
  state.ctx = { is_owner: true, permissions: [], role_name: "Owner", channel_overrides: {} };
  state.features = { benchmarking: true, posts: true, media: true, integrations_api: true };
});

afterEach(() => {
  cleanup();
});

describe("Growth IA", () => {
  it("renders Performance by default and shows Foodics overview when view=foodics", async () => {
    state.search = "tab=performance&view=foodics";
    render(<GrowthPage />);
    expect(await screen.findByTestId("foodics-analytics")).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: en.ia.tabs.performance })).toHaveAttribute("aria-selected", "true");
  });

  it("shows the visibility sub-pages for compare and rank-grid deep links", async () => {
    state.search = "tab=visibility&view=compare";
    const { rerender } = render(<GrowthPage />);
    expect(await screen.findByTestId("benchmark-compare-page")).toBeInTheDocument();

    state.search = "tab=visibility&view=rank-grid";
    rerender(<GrowthPage />);
    expect(await screen.findByTestId("local-rank-page")).toBeInTheDocument();
  });

  it("renders Content (posts/media) including Foodics menu/products view", async () => {
    state.search = "tab=content&view=foodics";
    render(<GrowthPage />);
    expect(await screen.findByTestId("posts-media-page")).toBeInTheDocument();
  });

  it("keeps Content reachable on plans that only have integrations_api", async () => {
    state.features = { benchmarking: false, posts: false, media: false, integrations_api: true };
    state.search = "tab=content&view=foodics";
    render(<GrowthPage />);

    expect(await screen.findByTestId("posts-media-page")).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: en.ia.tabs.content })).toHaveAttribute("aria-selected", "true");
    // Visibility is hidden (no benchmarking) but performance/content remain.
    expect(screen.queryByRole("tab", { name: en.ia.tabs.visibility })).not.toBeInTheDocument();
    expect(screen.getByRole("tab", { name: en.ia.tabs.performance })).toBeInTheDocument();
  });

  it("shows one upgrade card for a hidden visibility deep link", async () => {
    state.features = { benchmarking: false, posts: true, media: true, integrations_api: true };
    state.search = "tab=visibility";
    render(<GrowthPage />);

    expect(await screen.findByRole("status", { name: en.ia.upgradeTitle })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: en.ia.upgradeTitle })).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: en.ia.seePlans })).toHaveLength(1);
    expect(screen.queryByTestId("benchmark-page")).not.toBeInTheDocument();
  });

  it("denies staff", async () => {
    state.ctx = { is_owner: false, permissions: ["reviews.view"], role_name: "Agent", channel_overrides: {} };
    render(<GrowthPage />);
    expect(await screen.findByRole("heading", { name: en.permissions.title })).toBeInTheDocument();
  });
});
