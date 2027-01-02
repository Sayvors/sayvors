import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import en from "@/lib/i18n/en";

const api = vi.hoisted(() => ({ apiFetch: vi.fn() }));

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("next/image", () => ({
  default: (props: Record<string, unknown>) => {
    // eslint-disable-next-line @next/next/no-img-element
    return <img alt="" {...(props as { src?: string })} />;
  },
}));
vi.mock("@/lib/i18n/I18nProvider", () => ({
  useI18n: () => ({ t: en, locale: "en" }),
}));
vi.mock("@/lib/mutation-hooks", () => ({
  useApproveReply: () => ({ mutateAsync: vi.fn() }),
  useEditReply: () => ({ mutateAsync: vi.fn() }),
}));
vi.mock("@/lib/permissions", () => ({
  hasPermission: vi.fn(async () => true),
}));
vi.mock("@/lib/api-analytics", () => ({
  approveReply: vi.fn(),
  dismissReviewEdit: vi.fn(),
  editReply: vi.fn(),
  generateReply: vi.fn(),
  regenerateReply: vi.fn(),
  rejectReply: vi.fn(),
  verifyPostedReplies: vi.fn(async () => ({ healed: 0 })),
}));
vi.mock("@/lib/api-rag", () => ({ apiFetch: api.apiFetch }));
vi.mock("@/lib/api-billing", () => ({
  getEntitlements: vi.fn(async () => ({ features: { review_requests: true } })),
}));
vi.mock("@/components/LogoLoader", () => ({
  default: () => <div data-testid="logo-loader" />,
}));
vi.mock("@/components/dashboard/GoogleQuestionsCard", () => ({
  default: () => null,
}));
vi.mock("@/components/reviews/MeaningInspector", () => ({
  default: () => null,
}));
vi.mock("@/components/reviews/GoogleReviewCard", () => ({
  default: ({
    review,
  }: {
    review: { reviewer: string; comment: string; rating: number };
  }) => (
    <article data-testid="review-card">
      <h3>{review.reviewer}</h3>
      <p>{review.comment}</p>
      <span>{review.rating}</span>
    </article>
  ),
  GoogleStars: () => null,
  ReviewAvatar: () => null,
}));

async function openAllReviews() {
  await screen.findByText("Total reviews");
  fireEvent.click(screen.getByRole("button", { name: /^Total reviews/ }));
  await screen.findAllByTestId("review-card");
}

import ReviewsPage from "./page";

function makeReviews() {
  return Array.from({ length: 13 }, (_, i) => ({
    id: `rev-${i + 1}`,
    review_id: `rev-${i + 1}`,
    channel_id: "ch-1",
    reviewer_name: `Reviewer ${i + 1}`,
    rating: i === 5 ? 1 : 5,
    review_text: i === 5 ? "Special complaint text" : `Great service ${i + 1}`,
    created_at: `2026-12-${String(28 - i).padStart(2, "0")}T10:00:00Z`,
    replied: true,
  }));
}

function setupApi(reviews = makeReviews()) {
  api.apiFetch.mockImplementation(async (url: string) => {
    if (url === "/api/v1/channels?limit=100") {
      return {
        channels: [
          {
            id: "ch-1",
            platform: "google_reviews",
            listing_id: "loc-1",
            display_name: "Riyadh Branch",
          },
        ],
      };
    }
    if (url === "/api/v1/locations/groups") return [];
    if (url === "/api/v1/channels/google/import-sessions/latest") {
      return { session: { scope_days: 180 } };
    }
    if (url.startsWith("/api/v1/analytics/reviews/insights?")) {
      if (url.includes("removed=true")) return { items: [], total: 0 };
      const offset = Number(new URL("http://x" + url).searchParams.get("offset") || 0);
      const limit = Number(new URL("http://x" + url).searchParams.get("limit") || 200);
      return {
        items: reviews.slice(offset, offset + limit),
        total: reviews.length,
      };
    }
    if (url.startsWith("/api/v1/channels/ch-1/reviews?status=pending_approval")) {
      return { replies: [] };
    }
    throw new Error(`unexpected apiFetch ${url}`);
  });
}

function renderReviews() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <ReviewsPage />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  api.apiFetch.mockReset();
  setupApi();
});

afterEach(() => {
  cleanup();
});

describe("ReviewsPage inside Customers → Inbox → Google reviews", () => {
  it("shows accurate review counts and paginated pages using the shared pagination control", async () => {
    renderReviews();

    await openAllReviews();
    expect(screen.getAllByTestId("table-pagination-summary")[0]).toHaveTextContent(
      "Showing 1–10 of 13",
    );
    expect(screen.getAllByTestId("table-pagination-summary")).toHaveLength(2);
    expect(screen.getAllByText("Page 1 of 2")).toHaveLength(2);
    expect(screen.getAllByTestId("review-card")).toHaveLength(10);

    fireEvent.click(screen.getAllByRole("button", { name: "Next" })[0]);
    expect(screen.getAllByTestId("table-pagination-summary")[0]).toHaveTextContent(
      "Showing 11–13 of 13",
    );
    expect(screen.getAllByTestId("review-card")).toHaveLength(3);

    fireEvent.change(screen.getAllByLabelText("Rows per page")[0], {
      target: { value: "20" },
    });
    expect(screen.getAllByTestId("table-pagination-summary")[0]).toHaveTextContent(
      "Showing 1–13 of 13",
    );
    expect(screen.getAllByTestId("review-card")).toHaveLength(13);
  });

  it("filters by rating and search and clears filters", async () => {
    renderReviews();
    await openAllReviews();

    fireEvent.change(screen.getByLabelText("Rating"), {
      target: { value: "1" },
    });
    expect(screen.getAllByTestId("table-pagination-summary")[0]).toHaveTextContent(
      "Showing 1–1 of 1",
    );
    expect(screen.getByText("Reviewer 6")).toBeInTheDocument();
    expect(screen.queryByText("Reviewer 1")).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Rating"), { target: { value: "" } });
    fireEvent.change(screen.getByLabelText("Search reviews"), {
      target: { value: "special" },
    });
    expect(screen.getAllByTestId("review-card")).toHaveLength(1);
    expect(screen.getByText("Special complaint text")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Search reviews"), {
      target: { value: "no such review" },
    });
    expect(screen.getByText("No reviews match these filters.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    expect(screen.getAllByTestId("table-pagination-summary")[0]).toHaveTextContent(
      "Showing 1–10 of 13",
    );
  });

  it("backfills extra API pages using the reported total so counts stay accurate", async () => {
    setupApi(makeReviews().slice(0, 3));
    api.apiFetch.mockImplementation(async (url: string) => {
      if (url === "/api/v1/channels?limit=100") {
        return {
          channels: [
            {
              id: "ch-1",
              platform: "google_reviews",
              listing_id: "loc-1",
              display_name: "Riyadh Branch",
            },
          ],
        };
      }
      if (url === "/api/v1/locations/groups") return [];
      if (url.startsWith("/api/v1/analytics/reviews/insights?")) {
        if (url.includes("removed=true")) return { items: [], total: 0 };
        if (url.includes("offset=2")) {
          return { items: makeReviews().slice(2, 3), total: 3 };
        }
        return { items: makeReviews().slice(0, 2), total: 3 };
      }
      if (url.startsWith("/api/v1/channels/ch-1/reviews?status=pending_approval")) {
        return { replies: [] };
      }
      throw new Error(`unexpected apiFetch ${url}`);
    });

    renderReviews();
    await openAllReviews();
    expect(screen.getAllByTestId("review-card")).toHaveLength(3);
    await waitFor(() =>
      expect(api.apiFetch).toHaveBeenCalledWith(
        expect.stringContaining("offset=2"),
      ),
    );
  });

  it("routes the ask-for-review shortcut to the Review requests tab instead of duplicating it", async () => {
    renderReviews();
    await openAllReviews();
    expect(screen.getByRole("link", { name: /Ask for a review/ })).toHaveAttribute(
      "href",
      "/dashboard/growth?tab=reviewRequests",
    );
  });

  it("shows the import period chosen at connection", async () => {
    renderReviews();
    expect(
      await screen.findByText(
        en.reviews.stats.connectionPeriod.replace("{period}", en.reviews.stats.scope180),
      ),
    ).toBeInTheDocument();
  });

  it("orders reviews newest/oldest/by rating and filters by year", async () => {
    setupApi([
      { id: "r1", review_id: "r1", channel_id: "ch-1", reviewer_name: "Alpha", rating: 2, review_text: "old low", created_at: "2025-02-01T10:00:00Z", replied: true },
      { id: "r2", review_id: "r2", channel_id: "ch-1", reviewer_name: "Beta", rating: 5, review_text: "new high", created_at: "2026-11-01T10:00:00Z", replied: true },
      { id: "r3", review_id: "r3", channel_id: "ch-1", reviewer_name: "Gamma", rating: 4, review_text: "mid", created_at: "2026-06-01T10:00:00Z", replied: true },
    ]);
    renderReviews();
    await openAllReviews();
    const names = () =>
      screen.getAllByTestId("review-card").map((c) => c.querySelector("h3")?.textContent);
    expect(names()).toEqual(["Beta", "Gamma", "Alpha"]);

    fireEvent.change(screen.getByRole("combobox", { name: en.reviews.list.orderLabel }), {
      target: { value: "oldest" },
    });
    expect(names()).toEqual(["Alpha", "Gamma", "Beta"]);

    fireEvent.change(screen.getByRole("combobox", { name: en.reviews.list.orderLabel }), {
      target: { value: "highest" },
    });
    expect(names()).toEqual(["Beta", "Gamma", "Alpha"]);

    fireEvent.change(screen.getByRole("combobox", { name: en.reviews.list.allYears }), {
      target: { value: "2025" },
    });
    expect(names()).toEqual(["Alpha"]);
  });

  it("opens a filtered review slice with a breadcrumb when a summary card is clicked", async () => {
    renderReviews();
    await screen.findByText("Total reviews");
    const positiveTile = screen
      .getAllByRole("button", { name: /^Positive/ })
      .find((b) => b.hasAttribute("aria-pressed"));
    expect(positiveTile).toBeTruthy();
    fireEvent.click(positiveTile!);
    expect(screen.getAllByText("Positive (12)").length).toBeGreaterThan(0);
    expect(screen.getAllByTestId("review-card")).toHaveLength(10);
    fireEvent.click(screen.getByRole("button", { name: "Reviews" }));
    expect(screen.queryAllByText("Positive (12)")).toHaveLength(0);
    expect(screen.getByText("Total reviews")).toBeInTheDocument();
  });

  it("keeps every card count accurate to the reviews shown in its slice", async () => {
    renderReviews();
    await screen.findByText("Total reviews");

    const cardButton = (label: string) =>
      screen
        .getAllByRole("button", { name: new RegExp(`^${label}`) })
        .find((b) => b.hasAttribute("aria-pressed"));

    await waitFor(() =>
      expect(cardButton("Total reviews")!.textContent).toContain("13"),
    );

    const cases: [string, number][] = [
      ["Total reviews", 13],
      ["Unanswered", 0],
      ["Flagged", 0],
      ["Replied", 13],
      ["Positive", 12],
      ["Neutral", 0],
      ["Negative", 1],
      ["Abusive", 0],
      ["Removed", 0],
    ];

    for (const [label, count] of cases) {
      const tile = cardButton(label);
      expect(tile, `card ${label}`).toBeTruthy();
      expect(tile!.textContent).toContain(String(count));
      fireEvent.click(tile!);
      expect(screen.getAllByText(`${label} (${count})`).length).toBeGreaterThan(0);
      if (count === 0) {
        expect(screen.queryAllByTestId("review-card")).toHaveLength(0);
      } else {
        expect(screen.getAllByTestId("table-pagination-summary")[0]).toHaveTextContent(
          `of ${count}`,
        );
        expect(screen.getAllByTestId("review-card")).toHaveLength(Math.min(count, 10));
      }
      fireEvent.click(screen.getByRole("button", { name: "Reviews" }));
      expect(screen.getByText("Total reviews")).toBeInTheDocument();
    }

    // Sentiment reflects the dominant bucket and opens that exact slice.
    fireEvent.click(cardButton("Sentiment")!);
    expect(screen.getAllByText("Positive (12)").length).toBeGreaterThan(0);
  });
});
