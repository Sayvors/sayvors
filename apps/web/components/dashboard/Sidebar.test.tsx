import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ComponentProps } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const billing = vi.hoisted(() => ({
  getBudget: vi.fn(),
  getEntitlements: vi.fn(),
  getPlans: vi.fn(),
}));
const navState = vi.hoisted(() => ({ pathname: "/dashboard" }));
const state = vi.hoisted(() => ({
  team: undefined as
    | {
        is_owner: boolean;
        role_name?: string;
        permissions?: string[];
      }
    | undefined,
  features: undefined as Record<string, boolean> | undefined,
}));
let mobile = true;

vi.mock("next/navigation", () => ({ usePathname: () => navState.pathname }));
vi.mock("next/link", () => ({
  default: ({ href, children, ...props }: ComponentProps<"a">) => <a href={href} {...props}>{children}</a>,
}));
vi.mock("next/image", () => ({ default: () => null }));
vi.mock("@tanstack/react-query", () => ({
  useQuery: vi.fn((options: { queryKey?: readonly unknown[] }) => {
    const key = options?.queryKey;
    if (key?.[0] === "billing" && key?.[1] === "entitlements" && state.features) {
      return { data: { features: state.features } };
    }
    return { data: undefined };
  }),
}));
vi.mock("@/lib/use-team-context", () => ({
  useTeamContext: () => ({ data: state.team }),
}));
vi.mock("@/lib/api-billing", () => billing);
vi.mock("@/lib/api-rag", () => ({
  apiFetch: vi.fn().mockResolvedValue({ channels: [], connections: [] }),
}));
vi.mock("@/lib/i18n/I18nProvider", async () => {
  const en = await vi.importActual<typeof import("@/lib/i18n/en")>("@/lib/i18n/en");
  return { useI18n: () => ({ locale: "en", dir: "ltr", t: en.default }) };
});

import Sidebar from "./Sidebar";

beforeEach(() => {
  vi.clearAllMocks();
  mobile = true;
  navState.pathname = "/dashboard";
  state.team = undefined;
  state.features = undefined;
  billing.getBudget.mockResolvedValue({
    plan: "pro",
    balance_cents: 500,
    balance_dollars: 5,
    currency: "USD",
  });
  window.matchMedia = vi.fn().mockImplementation(() => ({
    matches: mobile,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  })) as unknown as typeof window.matchMedia;
});

describe("Sidebar mobile drawer", () => {
  it("makes the closed mobile drawer inert so its links leave keyboard order", async () => {
    render(<Sidebar />);
    const sidebar = document.getElementById("dashboard-sidebar")!;

    await waitFor(() => expect(sidebar).toHaveAttribute("aria-hidden", "true"));
    expect(sidebar).toHaveAttribute("inert");
  });

  it("removes inert and aria-hidden when the mobile drawer opens", async () => {
    render(<Sidebar />);
    const sidebar = document.getElementById("dashboard-sidebar")!;
    await waitFor(() => expect(sidebar).toHaveAttribute("inert"));

    fireEvent(window, new CustomEvent("open-nav-drawer"));

    await waitFor(() => expect(sidebar).not.toHaveAttribute("inert"));
    expect(sidebar).not.toHaveAttribute("aria-hidden");
  });

  it("keeps the desktop sidebar available to keyboard users", async () => {
    mobile = false;
    render(<Sidebar />);
    const sidebar = document.getElementById("dashboard-sidebar")!;

    await waitFor(() => expect(sidebar).not.toHaveAttribute("aria-hidden"));
    expect(sidebar).not.toHaveAttribute("inert");
  });
});

describe("Sidebar IA navigation", () => {
  it("renders six primary sections plus Settings and Help, with no old destinations", async () => {
    mobile = false;
    state.team = { is_owner: true, role_name: "Owner", permissions: [] };
    render(<Sidebar />);
    const nav = await screen.findByRole("navigation", { name: "Main navigation" });
    const links = within(nav).getAllByRole("link");

    expect(links.map((link) => link.getAttribute("href"))).toEqual([
      "/dashboard",
      "/dashboard/customers",
      "/dashboard/branches",
      "/dashboard/protection",
      "/dashboard/growth",
      "/dashboard/reports",
      "/dashboard/settings",
      "/dashboard/help",
    ]);
    expect(links.map((link) => link.textContent)).toEqual([
      "Today",
      "Customers",
      "Branches",
      "Protection",
      "Growth",
      "Reports",
      "Settings",
      "Help & guides",
    ]);
    // Legacy destinations are reachable via redirects, not primary nav.
    expect(within(nav).queryByRole("link", { name: "Analytics" })).toBeNull();
    expect(within(nav).queryByRole("link", { name: "Channels" })).toBeNull();
    expect(within(nav).queryByRole("link", { name: "Guard" })).toBeNull();
  });

  it("marks the section that owns an old path as active", async () => {
    mobile = false;
    navState.pathname = "/dashboard/reviews";
    state.team = { is_owner: true, permissions: [] };
    render(<Sidebar />);
    const nav = await screen.findByRole("navigation", { name: "Main navigation" });
    expect(within(nav).getByRole("link", { name: "Customers" })).toHaveAttribute(
      "aria-current",
      "page",
    );
  });

  it("shows only Today and Customers to Staff", async () => {
    mobile = false;
    state.team = { is_owner: false, role_name: "Agent", permissions: ["reviews.view"] };
    state.features = {
      reports: true,
      guard: true,
      branding: true,
      benchmarking: true,
      posts: true,
      media: true,
    };
    render(<Sidebar />);
    const nav = await screen.findByRole("navigation", { name: "Main navigation" });
    expect(within(nav).getAllByRole("link").map((l) => l.textContent)).toEqual([
      "Today",
      "Customers",
      "Help & guides",
    ]);
  });

  it("gives Managers Branches, Protection, Growth and Reports but not Settings", async () => {
    mobile = false;
    state.team = { is_owner: false, role_name: "Branch Manager", permissions: [] };
    state.features = {
      reports: true,
      guard: true,
      brand_protection: true,
      benchmarking: true,
      posts: true,
      media: true,
    };
    render(<Sidebar />);
    const nav = await screen.findByRole("navigation", { name: "Main navigation" });
    expect(within(nav).getAllByRole("link").map((l) => l.textContent)).toEqual([
      "Today",
      "Customers",
      "Branches",
      "Protection",
      "Growth",
      "ReportsPilot",
      "Help & guides",
    ]);
  });

  it("treats Admin role as owner tier for Settings", async () => {
    mobile = false;
    state.team = { is_owner: false, role_name: "Admin", permissions: [] };
    render(<Sidebar />);
    const nav = await screen.findByRole("navigation", { name: "Main navigation" });
    expect(within(nav).getByRole("link", { name: "Settings" })).toBeInTheDocument();
  });

  it("hides sections whose package features are not enabled and keeps one upgrade path", async () => {
    mobile = false;
    state.team = { is_owner: true, role_name: "Owner", permissions: [] };
    state.features = {
      reports: false,
      guard: false,
      brand_protection: false,
      benchmarking: false,
      posts: true,
      media: true,
    };
    render(<Sidebar />);
    const nav = await screen.findByRole("navigation", { name: "Main navigation" });
    const labels = within(nav).getAllByRole("link").map((l) => l.textContent);
    expect(labels).not.toContain("Protection");
    expect(labels).not.toContain("Reports");
    expect(labels).toContain("Growth");
    expect(labels).toContain("Settings");
  });
});

describe("Sidebar plan contrast", () => {
  it("uses full ink for plan labels on the violet surface", async () => {
    mobile = false;
    render(<Sidebar />);
    await screen.findByText("Pro");

    expect(screen.getByText("Plan")).toHaveClass("text-ink");
    expect(screen.getByText("Plan")).not.toHaveClass("text-ink/50");
    // N1: pilot pricing hides dollar/credit amounts. The secondary line stays
    // readable (neutral "View usage") with the same contrast contract.
    const usageLinks = screen.getAllByRole("link", { name: "View usage" });
    const creditLine = usageLinks.find((el) => el.textContent?.trim() === "View usage");
    expect(creditLine).toBeDefined();
    expect(creditLine).toHaveClass("text-ink");
    expect(creditLine).not.toHaveClass("text-ink/55");
    expect(screen.queryByText(/\$/)).not.toBeInTheDocument();
  });
});
