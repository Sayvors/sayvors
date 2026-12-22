import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ComponentProps } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const billing = vi.hoisted(() => ({
  getBudget: vi.fn(),
  getEntitlements: vi.fn(),
  getPlans: vi.fn(),
}));
const navState = vi.hoisted(() => ({ pathname: "/dashboard/ai-visibility" }));
let mobile = true;

vi.mock("next/navigation", () => ({ usePathname: () => navState.pathname }));
vi.mock("next/link", () => ({
  default: ({ href, children, ...props }: ComponentProps<"a">) => <a href={href} {...props}>{children}</a>,
}));
vi.mock("next/image", () => ({ default: () => null }));
vi.mock("@tanstack/react-query", () => ({ useQuery: vi.fn(() => ({ data: undefined })) }));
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
  navState.pathname = "/dashboard/ai-visibility";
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

describe("Sidebar nav order", () => {
  it("puts the most-used surfaces on top and groups the rest below Channels", async () => {
    mobile = false;
    render(<Sidebar />);
    const nav = await screen.findByRole("navigation", { name: "Main navigation" });
    const links = within(nav).getAllByRole("link");

    expect(links.slice(0, 5).map((link) => link.getAttribute("href"))).toEqual([
      "/dashboard",
      "/dashboard/analytics",
      "/dashboard/benchmark",
      "/dashboard/locations",
      "/dashboard/reviews",
    ]);
    expect(
      within(nav).getByRole("link", { name: "Customer feedback" }),
    ).toHaveAttribute("href", "/dashboard/customer-feedback");
    expect(within(nav).getByRole("link", { name: "Channels" })).toBeInTheDocument();

    const groups = within(nav)
      .getAllByRole("button")
      .filter((button) => button.getAttribute("aria-controls")?.startsWith("nav-group-"));
    expect(groups.map((button) => button.textContent)).toEqual([
      "Monitoring",
      "Content",
      "Customer care",
      "Insights",
      "Workspace",
    ]);
    expect(groups.every((button) => button.getAttribute("aria-expanded") === "false")).toBe(true);
    expect(within(nav).queryByRole("link", { name: "Guard" })).toBeNull();

    fireEvent.click(within(nav).getByRole("button", { name: "Monitoring" }));
    expect(within(nav).getByRole("link", { name: "Guard" })).toBeInTheDocument();
    const monitoring = nav.querySelector("#nav-group-monitoring") as HTMLElement;
    expect(within(monitoring).getAllByRole("link").map((link) => link.getAttribute("href"))).toEqual([
      "/dashboard/guard",
      "/dashboard/local-rank",
      "/dashboard/verification",
    ]);

    // One group open at a time.
    fireEvent.click(within(nav).getByRole("button", { name: "Content" }));
    expect(within(nav).queryByRole("link", { name: "Guard" })).toBeNull();
    const content = nav.querySelector("#nav-group-content") as HTMLElement;
    expect(within(content).getAllByRole("link").map((link) => link.getAttribute("href"))).toEqual([
      "/dashboard/posts-media",
      "/dashboard/outbox",
    ]);
  });

  it("auto-opens the group containing the current page", async () => {
    mobile = false;
    navState.pathname = "/dashboard/guard";
    render(<Sidebar />);
    const nav = await screen.findByRole("navigation", { name: "Main navigation" });
    expect(await within(nav).findByRole("link", { name: "Guard" })).toBeInTheDocument();
    expect(within(nav).getByRole("button", { name: "Monitoring" })).toHaveAttribute(
      "aria-expanded",
      "true",
    );
  });
});

describe("Sidebar plan contrast", () => {
  it("uses full ink for plan labels on the violet surface", async () => {
    mobile = false;
    render(<Sidebar />);
    await screen.findByText("Pro");

    expect(screen.getByText("Plan")).toHaveClass("text-ink");
    expect(screen.getByText("Plan")).not.toHaveClass("text-ink/50");
    expect(screen.getByRole("link", { name: "$5.00 AI credit left" })).toHaveClass("text-ink");
    expect(screen.getByRole("link", { name: "$5.00 AI credit left" })).not.toHaveClass("text-ink/55");
  });
});
