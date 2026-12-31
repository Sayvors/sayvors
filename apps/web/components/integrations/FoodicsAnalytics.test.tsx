import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import en from "@/lib/i18n/en";
import { apiFetch } from "@/lib/api-rag";
import FoodicsAnalytics from "./FoodicsAnalytics";

vi.mock("@/lib/api-rag", () => ({ apiFetch: vi.fn() }));
vi.mock("@/lib/i18n/I18nProvider", () => ({
  useI18n: () => ({ t: en, locale: "en" }),
}));
vi.mock("next/link", () => ({
  default: ({ href, children, className }: { href: string; children: React.ReactNode; className?: string }) => (
    <a href={href} className={className}>{children}</a>
  ),
}));

const mockedFetch = vi.mocked(apiFetch);

const CONNECTED = {
  connected: true,
  status: "active",
  days: 7,
  overview: {
    orders_today: 12,
    revenue_today: 1840,
    orders_yesterday: 9,
    revenue_yesterday: 1200,
    live_queue: 3,
    new_customers_week: 5,
    menu_unavailable: 0,
  },
  series: [
    { date: "2026-12-13", orders: 9, revenue: 1200 },
    { date: "2026-12-14", orders: 12, revenue: 1840 },
  ],
  top_items: [
    { name: "Chicken Burger", quantity: 18, revenue: 540 },
    { name: "Iced Latte", quantity: 11, revenue: 220 },
  ],
  peak_hours: Array.from({ length: 24 }, (_, h) => (h === 20 ? 7 : h === 19 ? 4 : 0)),
};

beforeEach(() => mockedFetch.mockResolvedValue(CONNECTED as never));
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("Foodics analytics cards", () => {
  it("renders the KPIs, best sellers and charts when connected", async () => {
    render(<FoodicsAnalytics days={7} />);

    expect(await screen.findByText("Orders today")).toBeInTheDocument();
    expect(screen.getByText("12")).toBeInTheDocument();
    expect(screen.getByText("1,840")).toBeInTheDocument();
    expect(screen.getByText("vs 9 yesterday")).toBeInTheDocument();
    expect(screen.getByText("Chicken Burger")).toBeInTheDocument();
    expect(screen.getByText(/18 sold/)).toBeInTheDocument();
    expect(screen.getByRole("img", { name: "Revenue trend" })).toBeInTheDocument();
    expect(screen.getByRole("img", { name: "Busiest hours" })).toBeInTheDocument();
    expect(mockedFetch).toHaveBeenCalledWith(
      "/api/v1/integrations/foodics/analytics?days=7",
    );
  });

  it("collapses to one connect state when Foodics is not connected", async () => {
    mockedFetch.mockResolvedValue({ connected: false } as never);

    render(<FoodicsAnalytics />);

    expect(await screen.findByText(/Foodics is not connected yet/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Connect Foodics" })).toHaveAttribute(
      "href",
      "/dashboard/settings?tab=connections&channel=foodics&view=settings",
    );
    expect(screen.queryByText("Orders today")).not.toBeInTheDocument();
  });

  it("says so honestly when there are no orders yet", async () => {
    mockedFetch.mockResolvedValue({
      ...CONNECTED,
      series: CONNECTED.series.map((p) => ({ ...p, orders: 0, revenue: 0 })),
      top_items: [],
      peak_hours: Array.from({ length: 24 }, () => 0),
    } as never);

    render(<FoodicsAnalytics />);

    expect(await screen.findByText("No orders in this window yet.")).toBeInTheDocument();
  });
});
