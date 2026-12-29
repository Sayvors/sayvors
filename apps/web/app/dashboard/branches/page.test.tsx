import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ComponentProps, ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import en from "@/lib/i18n/en";
import type { WorkspaceContext } from "@/lib/permissions";

const state = vi.hoisted(() => ({
  search: "tab=allBranches",
  ctx: null as WorkspaceContext | null,
}));

const api = vi.hoisted(() => ({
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
  getEntitlements: vi.fn(async () => null),
}));
vi.mock("@/lib/api-rag", () => ({ apiFetch: api.apiFetch }));
vi.mock("@/lib/location-posts", () => ({
  useLocationPosts: () => ({ posts: [], error: null }),
}));
vi.mock("@/components/LogoLoader", () => ({ default: () => <div data-testid="logo-loader" /> }));
vi.mock("@/components/dashboard/SectionTabs", async () => {
  const actual = await vi.importActual<typeof import("@/components/dashboard/SectionTabs")>(
    "@/components/dashboard/SectionTabs",
  );
  return { default: actual.default };
});
vi.mock("@/components/dashboard/GoogleLiveGallery", () => ({
  default: ({ initialBranchId }: { initialBranchId?: string }) => (
    <div data-testid="google-live-gallery" data-branch={initialBranchId || ""} />
  ),
}));
vi.mock("@/components/dashboard/GoogleQuestionsCard", () => ({
  default: ({ channelId }: { channelId: string }) => (
    <div data-testid="google-questions" data-channel={channelId} />
  ),
}));
vi.mock("@/app/dashboard/locations/page", () => ({
  default: ({
    extras,
    embedded,
    showNetworkMap,
    extraTab,
  }: {
    extras?: (ctx: { selectedId: string | null; isBulk: boolean; setActiveTab: (t: string) => void }) => ReactNode;
    embedded?: boolean;
    showNetworkMap?: boolean;
    extraTab?: { key: string; label: string } | null;
  }) => (
    <div
      data-testid="locations-page"
      data-embedded={String(Boolean(embedded))}
      data-network-map={String(showNetworkMap ?? true)}
      data-extra-tab={extraTab?.key ?? ""}
    >
      <div data-testid="extras-single">
        {extras?.({ selectedId: "loc-1", isBulk: false, setActiveTab: vi.fn() })}
      </div>
      <div data-testid="extras-bulk">{extras?.({ selectedId: "loc-1", isBulk: true, setActiveTab: vi.fn() })}</div>
      <div data-testid="extras-none">{extras?.({ selectedId: null, isBulk: false, setActiveTab: vi.fn() })}</div>
    </div>
  ),
}));

import BranchesPage from "./page";

function renderBranches() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <BranchesPage />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  state.search = "tab=allBranches";
  state.ctx = { is_owner: false, permissions: [], role_name: "Branch Manager", channel_overrides: {} };
  api.apiFetch.mockReset();
  api.apiFetch.mockImplementation(async (url: string) => {
    if (String(url).startsWith("/api/v1/locations")) {
      return [
        { id: "loc-1", name: "Olaya", status: "active", is_verified: true },
        { id: "loc-2", name: "Malqa", status: "inactive", is_verified: false, address: "Riyadh" },
      ];
    }
    if (String(url).startsWith("/api/v1/channels")) {
      return { channels: [{ id: "ch-1", platform: "google_reviews", listing_id: "loc-1" }] };
    }
    return {};
  });
});

afterEach(() => {
  cleanup();
});

describe("Branches IA", () => {
  it("renders the Locations page for All branches inside the redesigned shell", async () => {
    renderBranches();
    const locations = await screen.findByTestId("locations-page");
    expect(locations).toHaveAttribute("data-embedded", "true");
    expect(locations).toHaveAttribute("data-network-map", "false");
    expect(locations).toHaveAttribute("data-extra-tab", "profile-content");
    // Extras render only for a single selected branch, not bulk / no selection.
    expect(screen.getByTestId("extras-single").querySelector("[data-testid='google-live-gallery']")).toBeInTheDocument();
    expect(screen.getByTestId("extras-bulk")).toHaveTextContent(en.ia.profileContent.selectBranch);
    expect(screen.getByTestId("extras-none")).toHaveTextContent(en.ia.profileContent.selectBranch);
  });

  it("puts the section tabs on the right side of the Branches header", async () => {
    renderBranches();
    await screen.findByTestId("locations-page");
    const tablist = screen.getByRole("tablist", {
      name: en.ia.sections.branches,
    });
    expect(tablist.className).toContain("mb-0");
    expect(tablist.parentElement?.className).toContain("sm:flex-none");
    expect(tablist.parentElement?.parentElement?.className).toContain(
      "justify-between",
    );
  });

  it("shows the Needs attention panel and only problem branches", async () => {
    state.search = "tab=needsAttention";
    renderBranches();

    expect(await screen.findByText("Malqa")).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText("Olaya")).not.toBeInTheDocument());
    expect(screen.getByRole("link", { name: en.ia.openBranchProfile ?? en.dashboard.customers.openInbox })).toHaveAttribute(
      "href",
      "/dashboard/branches?tab=allBranches&branch=loc-2",
    );
  });

  it("shows the red attention dot on Needs attention only when a branch needs action", async () => {
    renderBranches();
    const tablist = await screen.findByRole("tablist", {
      name: en.ia.sections.branches,
    });
    const tab = screen.getByRole("tab", { name: new RegExp(en.ia.tabs.needsAttention) });
    await waitFor(() =>
      expect(tab.querySelector("[data-testid='section-tab-dot']")).toBeInTheDocument(),
    );
    expect(tab).toHaveTextContent(en.ia.branchesNeedAttention);
    expect(
      screen.getByRole("tab", { name: en.ia.tabs.allBranches }).querySelector("[data-testid='section-tab-dot']"),
    ).not.toBeInTheDocument();
    expect(tablist).toBeInTheDocument();
  });

  it("hides the red dot when every branch is active and verified", async () => {
    api.apiFetch.mockImplementation(async (url: string) =>
      String(url).startsWith("/api/v1/locations")
        ? [{ id: "loc-1", name: "Olaya", status: "active", is_verified: true }]
        : {},
    );
    renderBranches();
    await screen.findByTestId("locations-page");
    await waitFor(() =>
      expect(api.apiFetch).toHaveBeenCalledWith("/api/v1/locations"),
    );
    expect(
      screen.getByRole("tab", { name: en.ia.tabs.needsAttention }).querySelector("[data-testid='section-tab-dot']"),
    ).not.toBeInTheDocument();
  });

  it("denies staff", async () => {
    state.ctx = { is_owner: false, permissions: ["reviews.view"], role_name: "Agent", channel_overrides: {} };
    renderBranches();
    expect(await screen.findByRole("heading", { name: en.permissions.title })).toBeInTheDocument();
  });
});
