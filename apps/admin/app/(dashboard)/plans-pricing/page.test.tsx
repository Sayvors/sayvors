import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const params = vi.hoisted(() => ({ value: "" }));

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(params.value),
}));
vi.mock("../plans/page", () => ({ default: () => <p>catalog view</p> }));
vi.mock("../pricing/page", () => ({ default: () => <p>rates view</p> }));

import PlansPricingPage from "./page";

describe("Plans & pricing hub", () => {
  afterEach(cleanup);

  it("defaults to the catalog", () => {
    params.value = "";
    render(<PlansPricingPage />);

    expect(screen.getByText("catalog view")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Rates" }).getAttribute("href")).toBe(
      "/plans-pricing?tab=rates",
    );
  });

  it("renders the rates tab", () => {
    params.value = "tab=rates";
    render(<PlansPricingPage />);

    expect(screen.getByText("rates view")).toBeInTheDocument();
  });
});
