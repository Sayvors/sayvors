import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { apiFetch } from "@/lib/api-rag";
import RatingMovementSection from "./RatingMovementSection";

vi.mock("@/lib/api-rag", () => ({ apiFetch: vi.fn() }));
vi.mock("@/lib/i18n/I18nProvider", async () => {
  const en = await vi.importActual<{ default: unknown }>("@/lib/i18n/en");
  return { useI18n: () => ({ locale: "en", dir: "ltr", t: en.default }) };
});

const mockedFetch = vi.mocked(apiFetch);

const MOVEMENT = {
  months: [
    {
      month: "2026-10",
      avg_rating: 4.3,
      reviews: 4,
      delta: 0.5,
      direction: "up" as const,
      is_current: false,
    },
    {
      month: "2026-11",
      avg_rating: 4.2,
      reviews: 5,
      delta: -0.14,
      direction: "down" as const,
      is_current: false,
    },
    {
      month: "2026-12",
      avg_rating: 4.2,
      reviews: 2,
      delta: 0,
      direction: "flat" as const,
      is_current: true,
    },
  ],
  window_months: 6,
  as_of: "2026-12-20T00:00:00Z",
  current_month: "2026-12",
  current_month_start: "2026-12-01",
};

const GUARD_DAILY = {
  items: [
    { date: "2026-12-18", count: 0 },
    { date: "2026-12-19", count: 2 },
    { date: "2026-12-20", count: 1 },
  ],
  total: 3,
  days: 30,
};

beforeEach(() => {
  mockedFetch.mockImplementation(async (path: unknown) => {
    const value = String(path);
    if (value.startsWith("/api/v1/analytics/rating-movement")) {
      const url = new URL(value, "https://example.test");
      return {
        ...MOVEMENT,
        window_months: Number(url.searchParams.get("months") || 6),
      } as never;
    }
    if (value.startsWith("/api/v1/guard/changes/daily")) {
      return GUARD_DAILY as never;
    }
    throw new Error(`unexpected apiFetch ${value}`);
  });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function renderSection(periodDelta: number | null = -0.14) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <RatingMovementSection channelId="ch-1" periodDelta={periodDelta} days={30} />
    </QueryClientProvider>,
  );
}

describe("Rating movement analytics", () => {
  it("shows the dipped alert, monthly bars and daily Guard change bars", async () => {
    renderSection();

    expect(
      await screen.findByText("Rating dipped 0.14★ this month"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Check what changed and respond fast"),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Open reviews" }),
    ).toHaveAttribute("href", "/dashboard/reviews");
    expect(
      screen.getAllByRole("link", { name: "Open Guard" })[0],
    ).toHaveAttribute("href", "/dashboard/guard");

    expect(await screen.findByText("+0.50")).toBeInTheDocument();
    expect(screen.getByText("-0.14")).toBeInTheDocument();
    expect(screen.getByText("Up")).toBeInTheDocument();
    expect(screen.getByText("Down")).toBeInTheDocument();

    expect(
      await screen.findByText("3 changes in this window"),
    ).toBeInTheDocument();
    expect(screen.getByTitle(/2 changes/)).toBeInTheDocument();
    expect(
      mockedFetch,
    ).toHaveBeenCalledWith("/api/v1/analytics/rating-movement?months=6&channel_id=ch-1");
    expect(
      mockedFetch,
    ).toHaveBeenCalledWith("/api/v1/guard/changes/daily?days=30&channel_id=ch-1");
  });

  it("shows an update-plan card instead of an error when Guard is not in the plan", async () => {
    const { EntitlementError } = await import("@/lib/entitlements");
    mockedFetch.mockImplementation(async (path: unknown) => {
      const value = String(path);
      if (value.startsWith("/api/v1/analytics/rating-movement")) {
        return MOVEMENT as never;
      }
      if (value.startsWith("/api/v1/guard/changes/daily")) {
        throw new EntitlementError({
          feature: "guard",
          message: "Feature 'guard' is not included in plan 'core'.",
        });
      }
      throw new Error(`unexpected apiFetch ${value}`);
    });

    renderSection(0.2);

    // Rating movement still renders for Core.
    expect(await screen.findByText("+0.50")).toBeInTheDocument();
    // The Guard card renders the plan gate, not a load failure.
    const lock = await screen.findByText("Guard alerts needs a higher plan");
    expect(lock).toBeInTheDocument();
    const update = screen.getByRole("link", { name: "Update plan" });
    expect(update).toHaveAttribute("href", "/dashboard/plans");
    expect(screen.queryByText(/Could not load rating movement analysis/)).not.toBeInTheDocument();
  });

  it("refetches when month and Guard day filters change", async () => {
    renderSection(0.2);
    expect(await screen.findByText("+0.50")).toBeInTheDocument();
    expect(
      screen.queryByText(/Rating dipped/),
    ).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "12m" }));
    fireEvent.click(screen.getByRole("button", { name: "90d" }));

    await waitFor(() =>
      expect(mockedFetch).toHaveBeenCalledWith(
        "/api/v1/analytics/rating-movement?months=12&channel_id=ch-1",
      ),
    );
    await waitFor(() =>
      expect(mockedFetch).toHaveBeenCalledWith(
        "/api/v1/guard/changes/daily?days=90&channel_id=ch-1",
      ),
    );
  });
});
