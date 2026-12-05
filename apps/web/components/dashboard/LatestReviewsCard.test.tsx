import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";

const api = vi.hoisted(() => ({ fetchInsights: vi.fn() }));
const query = vi.hoisted(() => ({ refetch: vi.fn() }));

vi.mock("@/lib/api-analytics", () => api);
vi.mock("@tanstack/react-query", () => ({ useQuery: vi.fn() }));
vi.mock("@/lib/i18n/I18nProvider", async () => {
  const actual = await vi.importActual<typeof import("@/lib/i18n/I18nProvider")>(
    "@/lib/i18n/I18nProvider",
  );
  const en = await vi.importActual<typeof import("@/lib/i18n/en")>("@/lib/i18n/en");
  return { ...actual, useI18n: () => ({ locale: "en", dir: "ltr", t: en.default }) };
});

import { useQuery } from "@tanstack/react-query";
import type { ReviewInsight } from "@/lib/api-analytics";
import LatestReviewsCard from "./LatestReviewsCard";

function review(over: Partial<ReviewInsight> = {}): ReviewInsight {
  return {
    id: "row-1",
    channel_id: "chan-1",
    review_id: "google-1",
    rating: 5,
    review_text: "Great service and fast repair.",
    reviewer_name: "Sara Ahmed",
    reviewer_photo_url: null,
    sentiment: "positive",
    sentiment_score: 0.9,
    topics: [],
    products: [],
    problems: [],
    replied: false,
    replied_at: null,
    edited: false,
    edited_at: null,
    previous_rating: null,
    previous_review_text: null,
    review_updated_at: null,
    created_at: new Date().toISOString(),
    ...over,
  };
}

function mockQuery(overrides: Record<string, unknown> = {}) {
  vi.mocked(useQuery).mockReturnValue({
    data: undefined,
    isPending: false,
    isError: false,
    refetch: query.refetch,
    ...overrides,
  } as never);
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("LatestReviewsCard", () => {
  it("renders the newest reviews with a link to the reviews page", () => {
    mockQuery({
      data: {
        total: 2,
        items: [
          review(),
          review({
            id: "row-2",
            rating: 3,
            replied: true,
            review_text: "The wait was long but the staff were kind.",
          }),
        ],
      },
    });
    render(<LatestReviewsCard />);

    expect(screen.getByText("Latest reviews")).toBeInTheDocument();
    expect(screen.getAllByText("Sara Ahmed")).toHaveLength(2);
    expect(screen.getByText("Great service and fast repair.")).toBeInTheDocument();
    expect(screen.getByText("Replied")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /view all/i })).toHaveAttribute(
      "href",
      "/dashboard/reviews",
    );
  });

  it("shows the empty state when there are no reviews", () => {
    mockQuery({ data: { total: 0, items: [] } });
    render(<LatestReviewsCard />);

    expect(screen.getByText("No reviews yet")).toBeInTheDocument();
  });

  it("shows a retry row on error instead of raw backend text", () => {
    mockQuery({ isError: true });
    render(<LatestReviewsCard />);

    expect(screen.getByRole("alert")).toHaveTextContent(
      "Could not load the latest reviews.",
    );
    expect(screen.getByRole("button", { name: /retry/i })).toBeInTheDocument();
  });
});
