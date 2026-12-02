import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import PeriodTable from "./PeriodTable";
import type { ComparisonSubject, SubjectReviews } from "@/lib/api-benchmark";

function subject(
  key: string,
  kind: "own" | "saved",
  metrics: Partial<ComparisonSubject["metrics"]>,
): ComparisonSubject {
  return {
    key,
    kind,
    id: key,
    available: true,
    reason: null,
    name: kind === "own" ? "My Branch" : "Rival",
    address: null,
    verified: false,
    data_source: kind === "own" ? "sayvors_analytics" : "google_places",
    metrics: {
      total_reviews: 0,
      reviews_last_day: 0,
      reviews_last_week: 0,
      reviews_last_month: 0,
      reviews_last_year: 0,
      avg_rating: 4,
      total_ratings: 0,
      five_star: null,
      four_star: null,
      one_star: null,
      star_share_base: null,
      impressions: null,
      calls: null,
      period_reviews: null,
      period_reviews_basis: null,
      rating_change: null,
      period_impressions: null,
      period_calls: null,
      sample_size: null,
      sample_capped: false,
      ...metrics,
    },
    facts: {
      positive_pct: null,
      negative_pct: null,
      branch: null,
      services: [],
      top_problems: [],
      named_team: [],
    },
    notes: [],
    tags: [],
  };
}

function reviewSummary(
  key: string,
  windowTotal: number,
  capped: boolean,
): SubjectReviews {
  return {
    key,
    name: key,
    summary: {
      total: 900,
      sampled: 10,
      window_total: windowTotal,
      answered: Math.round(windowTotal / 2),
      unanswered: windowTotal - Math.round(windowTotal / 2),
      response_rate: 50,
      sample_capped: capped,
      evidence_basis: key.startsWith("own:") ? "stored_window" : "cached_sample",
    },
    reviews: [],
  };
}

describe("PeriodTable", () => {
  it("labels a capped competitor at the review cap and never shows a period average rating", () => {
    const subjects = [
      subject("own:mine", "own", {
        period_reviews: 12,
        period_reviews_basis: "stored_rows",
        rating_change: -0.1,
        sample_size: 12,
      }),
      subject("saved:rival", "saved", {
        period_reviews: 250,
        period_reviews_basis: "sampled",
        rating_change: 0.2,
        sample_size: 250,
        sample_capped: true,
      }),
    ];
    render(
      <PeriodTable
        subjects={subjects}
        reviews={[reviewSummary("own:mine", 12, false), reviewSummary("saved:rival", 250, true)]}
        mainKey="own:mine"
        windowLabel="Last 90 days"
        reviewsLoading={false}
      />,
    );

    expect(screen.getAllByText("At review cap").length).toBeGreaterThan(0);
    expect(screen.getByText("12")).toBeInTheDocument();
    expect(screen.getByText("+0.20")).toBeInTheDocument();
    expect(screen.queryByText("Average rating in period")).not.toBeInTheDocument();
    expect(screen.queryByText(/sampled/i)).not.toBeInTheDocument();
  });
});
