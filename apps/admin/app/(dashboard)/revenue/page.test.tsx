import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const params = vi.hoisted(() => ({ value: "" }));

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(params.value),
}));
vi.mock("../billing/page", () => ({ default: () => <p>wallets view</p> }));
vi.mock("../financials/page", () => ({ default: () => <p>books view</p> }));
vi.mock("../requests/page", () => ({ default: () => <p>requests view</p> }));
vi.mock("../budget-alarms/page", () => ({ default: () => <p>alarms view</p> }));

import RevenuePage from "./page";

describe("Revenue hub", () => {
  afterEach(cleanup);

  it("defaults to wallets and links every view", () => {
    params.value = "";
    render(<RevenuePage />);

    expect(screen.getByText("wallets view")).toBeInTheDocument();
    for (const [label, key] of [
      ["Wallets", "wallets"],
      ["Monthly books", "books"],
      ["Requests", "requests"],
      ["Alarms", "alarms"],
    ]) {
      expect(screen.getByRole("link", { name: label }).getAttribute("href")).toBe(
        `/revenue?tab=${key}`,
      );
    }
  });

  it("renders the requested tab", () => {
    params.value = "tab=books";
    render(<RevenuePage />);

    expect(screen.getByText("books view")).toBeInTheDocument();
  });

  it("falls back to wallets for an unknown tab", () => {
    params.value = "tab=nonsense";
    render(<RevenuePage />);

    expect(screen.getByText("wallets view")).toBeInTheDocument();
  });
});
