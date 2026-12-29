import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import type { ComponentProps } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const state = vi.hoisted(() => ({ locale: "en" as "en" | "ar" }));

vi.mock("@/lib/i18n/I18nProvider", async () => {
  const enMod = await vi.importActual<typeof import("@/lib/i18n/en")>("@/lib/i18n/en");
  const arMod = await vi.importActual<typeof import("@/lib/i18n/ar")>("@/lib/i18n/ar");
  return {
    useI18n: () => ({
      locale: state.locale,
      t: state.locale === "ar" ? arMod.default : enMod.default,
    }),
  };
});
vi.mock("next/link", () => ({
  default: ({ href, children, className }: ComponentProps<"a">) => (
    <a href={href} className={className}>
      {children}
    </a>
  ),
}));
vi.mock("@/components/integrations/FoodicsAnalytics", () => ({
  default: () => <div data-testid="foodics-analytics" />,
}));
vi.mock("@/components/integrations/FoodicsBranches", () => ({
  default: () => <div data-testid="foodics-branches" />,
}));
vi.mock("@/components/integrations/FoodicsCard", () => ({
  default: () => <div data-testid="foodics-card" />,
}));
vi.mock("@/components/integrations/FoodicsMenu", () => ({
  default: () => <div data-testid="foodics-menu" />,
}));
vi.mock("@/components/integrations/FoodicsProducts", () => ({
  default: () => <div data-testid="foodics-products" />,
}));

import FoodicsPage from "./page";

beforeEach(() => {
  state.locale = "en";
  window.history.replaceState({}, "", "/dashboard/channels/foodics");
});

afterEach(() => {
  cleanup();
  window.history.replaceState({}, "", "/");
});

describe("Foodics hub", () => {
  it("renders all five surfaces standalone and switches tabs", () => {
    render(<FoodicsPage />);
    expect(screen.getByRole("heading", { name: "Foodics POS" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Channels/ })).toHaveAttribute(
      "href",
      "/dashboard/settings?tab=connections",
    );
    expect(
      screen.getAllByRole("button").map((b) => b.textContent),
    ).toEqual(["Overview", "Branches", "Products", "Menu", "Settings"]);
    expect(screen.getByTestId("foodics-analytics")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Branches" }));
    expect(screen.getByTestId("foodics-branches")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Products" }));
    expect(screen.getByTestId("foodics-products")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Menu" }));
    expect(screen.getByTestId("foodics-menu")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    expect(screen.getByTestId("foodics-card")).toBeInTheDocument();
  });

  it("restricts surfaces when embedded in Settings and hides the back link", () => {
    render(
      <FoodicsPage
        embedded
        availableTabs={["branches", "settings"]}
        initialTab="branches"
      />,
    );
    expect(screen.queryByRole("link", { name: /Channels/ })).not.toBeInTheDocument();
    expect(screen.getAllByRole("button").map((b) => b.textContent)).toEqual([
      "Branches",
      "Settings",
    ]);
    expect(screen.getByTestId("foodics-branches")).toBeInTheDocument();
    expect(screen.queryByTestId("foodics-analytics")).not.toBeInTheDocument();
    expect(screen.queryByTestId("foodics-products")).not.toBeInTheDocument();
    expect(screen.queryByTestId("foodics-menu")).not.toBeInTheDocument();
  });

  it("falls back to the first available tab when initialTab is outside the surface", () => {
    render(
      <FoodicsPage
        embedded
        availableTabs={["branches", "settings"]}
        initialTab="products"
      />,
    );
    expect(screen.getByTestId("foodics-branches")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Products" })).not.toBeInTheDocument();
  });

  it("updates the active tab when initialTab changes (Settings view switches)", () => {
    const { rerender } = render(
      <FoodicsPage embedded availableTabs={["branches", "settings"]} initialTab="branches" />,
    );
    expect(screen.getByTestId("foodics-branches")).toBeInTheDocument();
    rerender(
      <FoodicsPage embedded availableTabs={["branches", "settings"]} initialTab="settings" />,
    );
    expect(screen.getByTestId("foodics-card")).toBeInTheDocument();
    expect(screen.queryByTestId("foodics-branches")).not.toBeInTheDocument();
  });

  it("honours legacy ?tab / ?view bookmarks on the standalone route", () => {
    window.history.replaceState({}, "", "/dashboard/channels/foodics?tab=products");
    const { unmount } = render(<FoodicsPage />);
    expect(screen.getByTestId("foodics-products")).toBeInTheDocument();
    unmount();

    window.history.replaceState({}, "", "/dashboard/channels/foodics?view=menu");
    render(<FoodicsPage />);
    expect(screen.getByTestId("foodics-menu")).toBeInTheDocument();
  });

  it("ignores a disallowed legacy query tab on a restricted surface", () => {
    window.history.replaceState({}, "", "/dashboard/channels/foodics?tab=menu");
    render(
      <FoodicsPage
        embedded
        availableTabs={["branches", "settings"]}
        initialTab="settings"
      />,
    );
    // Query reading is skipped while embedded, and menu is not part of the surface.
    expect(screen.getByTestId("foodics-card")).toBeInTheDocument();
    expect(screen.queryByTestId("foodics-menu")).not.toBeInTheDocument();
  });

  it("renders Arabic tab labels in parity", () => {
    state.locale = "ar";
    render(<FoodicsPage />);
    expect(screen.getByRole("heading", { name: "Foodics POS" })).toBeInTheDocument();
    expect(screen.getAllByRole("button").map((b) => b.textContent)).toEqual([
      "نظرة عامة",
      "الفروع",
      "المنتجات",
      "القائمة",
      "الإعدادات",
    ]);
    expect(screen.getByRole("link", { name: /القنوات/ })).toBeInTheDocument();
  });
});
