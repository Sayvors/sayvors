import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import TrendChart from "./TrendChart";
import { buildTrendSeries, sharedTimeDomain } from "@/lib/benchmark-trend";
import type { SubjectHistory } from "@/lib/api-benchmark";

const history: SubjectHistory[] = [
  {
    key: "own:mine",
    kind: "own",
    name: "Your Branch",
    points: [
      { at: "2026-10-01T00:00:00Z", rating: 4.5, reviews: 10 },
      { at: "2026-10-15T00:00:00Z", rating: 4.7, reviews: 14 },
      { at: "2026-11-01T00:00:00Z", rating: 4.8, reviews: 18 },
    ],
  },
  {
    key: "saved:peer",
    kind: "saved",
    name: "Competitor",
    points: [
      { at: "2026-10-01T00:00:00Z", rating: 4.2, reviews: 20 },
      { at: "2026-10-15T00:00:00Z", rating: 4.3, reviews: 24 },
      { at: "2026-11-01T00:00:00Z", rating: 4.4, reviews: 30 },
    ],
  },
];

describe("benchmark trend data", () => {
  it("builds cumulative review growth rather than noisy interval velocity", () => {
    const series = buildTrendSeries(history, "reviews");
    expect(series.find((row) => row.key === "own:mine")?.points.map((p) => p.value)).toEqual([10, 14, 18]);
  });

  it("shares one date domain across every series", () => {
    const domain = sharedTimeDomain([
      ...buildTrendSeries(history, "rating"),
      ...buildTrendSeries(history, "reviews"),
    ]);
    expect(domain.start).toBe(new Date("2026-10-01T00:00:00Z").getTime());
    expect(domain.end).toBe(new Date("2026-11-01T00:00:00Z").getTime());
  });
});

describe("TrendChart", () => {
  it("renders the review growth panel without the average rating chart", () => {
    const { container } = render(
      <TrendChart history={history} title="Where is it heading?" mainKey="own:mine" windowLabel="Last 90 days" />,
    );

    expect(screen.getByRole("heading", { name: "Where is it heading?" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Average rating" })).not.toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Review growth" })).toBeInTheDocument();
    expect(screen.getAllByText("Last 90 days").length).toBeGreaterThan(0);
    expect(
      container.querySelector('polyline[data-chart="reviews"][data-own="true"]'),
    ).toBeInTheDocument();
  });

  it("emphasizes the selected branch without relying on color alone", () => {
    const { container } = render(
      <TrendChart history={history} title="Where is it heading?" mainKey="own:mine" />,
    );

    const ownLine = container.querySelector('polyline[data-chart="reviews"][data-own="true"]');
    expect(ownLine).toHaveAttribute("stroke-width", "3");
    expect(ownLine).toHaveAttribute("data-label", "Your Branch");
  });

  it("shows review growth deltas in the accessible summary", () => {
    render(<TrendChart history={history} title="Where is it heading?" mainKey="own:mine" />);

    expect(screen.getByText(/Your Branch added 8 reviews/i)).toBeInTheDocument();
    expect(screen.queryByText(/rating changed by/i)).not.toBeInTheDocument();
  });

  it("renders an explicit insufficient-history state", () => {
    render(
      <TrendChart
        history={[{ key: "own:mine", kind: "own", name: "Your Branch", points: [] }]}
        title="Where is it heading?"
        mainKey="own:mine"
      />,
    );

    expect(screen.getByText(/Not enough history yet/i)).toBeInTheDocument();
  });

  it("shows a current-only dot for businesses with one snapshot", () => {
    const { container } = render(
      <TrendChart
        history={[
          ...history,
          { key: "saved:new", kind: "saved", name: "New Competitor", points: [history[1].points[0]] },
        ]}
        title="Where is it heading?"
        mainKey="own:mine"
      />,
    );

    expect(
      screen.getAllByText("New Competitor").some((el) => el.closest("li")?.textContent?.includes("current only")),
    ).toBe(true);
    const line = container.querySelector('polyline[data-label="New Competitor"]');
    expect(line?.parentElement?.querySelector("circle")).toBeInTheDocument();
  });

  it("shows a retryable history error instead of insufficient history", () => {
    const onRetry = vi.fn();
    render(
      <TrendChart
        history={[]}
        title="Where is it heading?"
        mainKey="own:mine"
        loading={false}
        error={new Error("history unavailable")}
        onRetry={onRetry}
      />,
    );

    expect(screen.getByRole("alert")).toHaveTextContent("Could not load history.");
    expect(screen.queryByText(/Not enough history yet/i)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(onRetry).toHaveBeenCalledOnce();
  });
});
