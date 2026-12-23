import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { apiFetch } from "@/lib/api-rag";
import LocalRankPage from "./page";

vi.mock("@/lib/api-rag", () => ({ apiFetch: vi.fn() }));
vi.mock("@/lib/i18n/I18nProvider", () => ({
  useI18n: () => ({ locale: "en" }),
}));

const mockedFetch = vi.mocked(apiFetch);

const RUN = {
  id: "run-1",
  channel_id: "ch1",
  keyword: "coffee shop",
  grid_size: 3,
  radius_m: 3000,
  center: { lat: 27.0, lng: 49.65 },
  avg_rank: 3.2,
  top3_share: 0.444,
  found_share: 0.889,
  points: [
    { row: 0, col: 0, lat: 1, lng: 1, rank: null, found: false, source: "places" },
    { row: 0, col: 1, lat: 1, lng: 1, rank: 2, found: true, source: "places" },
    { row: 0, col: 2, lat: 1, lng: 1, rank: 14, found: true, source: "places" },
    { row: 1, col: 0, lat: 1, lng: 1, rank: 7, found: true, source: "places" },
    { row: 1, col: 1, lat: 1, lng: 1, rank: 1, found: true, source: "places" },
    { row: 1, col: 2, lat: 1, lng: 1, rank: 3, found: true, source: "places" },
    { row: 2, col: 0, lat: 1, lng: 1, rank: 5, found: true, source: "places" },
    { row: 2, col: 1, lat: 1, lng: 1, rank: null, found: false, source: null, error: "blocked" },
    { row: 2, col: 2, lat: 1, lng: 1, rank: 9, found: true, source: "places" },
  ],
  source: "places",
  status: "partial",
  cost_requests: 8,
  created_at: "2026-12-10T09:00:00Z",
};

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <LocalRankPage />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  mockedFetch.mockImplementation(async (url: unknown) => {
    const path = String(url);
    if (path.includes("/channels?limit=100")) {
      return { channels: [{ id: "ch1", display_name: "Jubail Branch", platform: "google_reviews" }] };
    }
    if (path.includes("/local-rank/runs")) {
      return { items: [RUN], month_requests: 8, month_limit: 500, grid_sizes: [3, 5, 7] };
    }
    return {};
  });
});

afterEach(() => {
  cleanup();
  mockedFetch.mockReset();
});

describe("rank grid page", () => {
  it("renders the heatmap with ranks, summary and the official-data badge", async () => {
    renderPage();

    // Keyword and average appear in both the heatmap card and the history.
    expect((await screen.findAllByText("coffee shop")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("#3.2").length).toBeGreaterThan(0); // avg rank
    expect(screen.getByText("44%")).toBeInTheDocument(); // top-3 share
    expect(screen.getByText("Official Places data")).toBeInTheDocument();
    expect(screen.getByText("8 / 500 searches this month")).toBeInTheDocument();
    // A rank cell, a not-found cell and a failed cell all render distinctly.
    expect(screen.getByTitle("#14")).toBeInTheDocument();
    expect(screen.getByTitle("Not found")).toBeInTheDocument();
    expect(screen.getByTitle("Failed: blocked")).toBeInTheDocument();
  });

  it("shows an honest empty state before the first run", async () => {
    mockedFetch.mockImplementation(async (url: unknown) => {
      const path = String(url);
      if (path.includes("/channels?limit=100")) {
        return { channels: [{ id: "ch1", display_name: "Jubail Branch", platform: "google_reviews" }] };
      }
      if (path.includes("/local-rank/runs")) {
        return { items: [], month_requests: 0, month_limit: 500, grid_sizes: [3, 5, 7] };
      }
      return {};
    });

    renderPage();

    expect(await screen.findByText("No grid yet")).toBeInTheDocument();
  });

  it("explains grid sizes and how each point is searched below the grid", async () => {
    renderPage();

    expect(
      await screen.findByRole("heading", { name: "How to read this grid" }),
    ).toBeInTheDocument();
    expect(screen.getByText("What 3×3, 5×5 and 7×7 mean")).toBeInTheDocument();
    expect(
      screen.getByText(/same 6 km × 6 km square around the branch/),
    ).toBeInTheDocument();
    expect(screen.getByText("How Sayvors searches each point")).toBeInTheDocument();
    expect(screen.getByText("What the numbers mean")).toBeInTheDocument();
    expect(screen.getByText(/Top row = north, bottom row = south/)).toBeInTheDocument();
    expect(screen.getByText("3 km")).toBeInTheDocument();
    expect(screen.getByText("1.5 km")).toBeInTheDocument();
    expect(screen.getByText("1 km")).toBeInTheDocument();
  });

  it("overlays a tracked competitor rank when selected", async () => {
    const RUN_WITH_COMPETITOR = {
      ...RUN,
      competitors: [
        { place_id: "comp-1", name: "Rival Coffee", category: "Cafe" },
      ],
      points: RUN.points.map((point) =>
        point.row === 0 && point.col === 2
          ? { ...point, competitor_ranks: { "comp-1": 4 } }
          : { ...point, competitor_ranks: {} },
      ),
    };
    mockedFetch.mockImplementation(async (url: unknown) => {
      const path = String(url);
      if (path.includes("/channels?limit=100")) {
        return {
          channels: [
            { id: "ch1", display_name: "Jubail Branch", platform: "google_reviews" },
          ],
        };
      }
      if (path.includes("/local-rank/runs")) {
        return {
          items: [RUN_WITH_COMPETITOR],
          month_requests: 8,
          month_limit: 500,
          grid_sizes: [3, 5, 7],
        };
      }
      return {};
    });

    renderPage();
    expect(await screen.findByText("Competitor overlay")).toBeInTheDocument();
    const rival = screen.getByRole("button", { name: "Rival Coffee" });
    fireEvent.click(rival);

    expect(
      await screen.findByTitle("#14 · Rival Coffee: #4"),
    ).toBeInTheDocument();
    expect(screen.getByTitle("Not found · Rival Coffee: not top 20")).toBeInTheDocument();
  });
});
