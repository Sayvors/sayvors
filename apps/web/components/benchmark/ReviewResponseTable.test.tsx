import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import ReviewResponseTable from "./ReviewResponseTable";
import type { SubjectReviews } from "@/lib/api-benchmark";

const subjects: SubjectReviews[] = [
  {
    key: "own:mine",
    name: "My Branch",
    summary: { total: 3, sampled: 3, window_total: 3, answered: 1, unanswered: 2, response_rate: 33.3, sample_capped: false, evidence_basis: "stored_window" },
    reviews: [],
  },
  {
    key: "saved:peer",
    name: "Competitor",
    summary: { total: 70, sampled: 0, window_total: 250, answered: 0, unanswered: 250, response_rate: 0, sample_capped: true, evidence_basis: "cached_sample" },
    reviews: [],
  },
  {
    key: "saved:empty",
    name: "No sample",
    summary: { total: 70, sampled: 0, window_total: 0, answered: 0, unanswered: 0, response_rate: null, sample_capped: false, evidence_basis: "cached_sample" },
    reviews: [],
  },
];

describe("ReviewResponseTable", () => {
  it("shows reviews in period, answered, unanswered and response rate per business", () => {
    render(<ReviewResponseTable subjects={subjects} loading={false} />);

    expect(screen.getByRole("table", { name: "Review responses" })).toBeInTheDocument();
    expect(screen.getByText("At review cap")).toBeInTheDocument();
    expect(screen.getByText("33.3%").closest("td")).toHaveAttribute("data-tone", "weak");
    expect(screen.getByText("Answered")).toBeInTheDocument();
    expect(screen.getByText("Not answered")).toBeInTheDocument();
    expect(screen.queryByText("Total reviews")).not.toBeInTheDocument();
    expect(screen.queryByText("Reviews shown")).not.toBeInTheDocument();
  });

  it("does not invent response counts when no review sample exists", () => {
    render(<ReviewResponseTable subjects={subjects} loading={false} />);

    expect(screen.getAllByText("No reviews in this period").length).toBeGreaterThan(0);
  });

  it("uses plain period language instead of sample jargon", () => {
    render(<ReviewResponseTable subjects={subjects} loading={false} />);

    expect(screen.queryByText(/sampled/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/cached sample/i)).not.toBeInTheDocument();
  });

  it("shows a retryable error instead of an empty table", () => {
    const onRetry = vi.fn();
    render(
      <ReviewResponseTable
        subjects={[]}
        loading={false}
        error={new Error("reviews unavailable")}
        onRetry={onRetry}
      />,
    );

    expect(screen.getByRole("alert")).toHaveTextContent("Could not load review responses.");
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(onRetry).toHaveBeenCalledOnce();
  });
});
