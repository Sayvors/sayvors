import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import en from "@/lib/i18n/en";

const api = vi.hoisted(() => ({
  fetchReviewRequests: vi.fn(),
  retryReviewRequest: vi.fn(),
  retryFailedReviewRequests: vi.fn(),
  cancelReviewRequest: vi.fn(),
}));

vi.mock("@/lib/i18n/I18nProvider", () => ({
  useI18n: () => ({ t: en, locale: "en" }),
}));
vi.mock("@/lib/use-feature", () => ({
  useFeatureEnabled: () => true,
}));
vi.mock("@/lib/clipboard", () => ({
  copyToClipboard: vi.fn(async () => true),
}));
vi.mock("@/components/billing/PlanRequiredCard", () => ({
  default: () => <div data-testid="plan-required" />,
}));
vi.mock("@/lib/api-analytics", () => api);

import ReviewRequestLog from "./ReviewRequestLog";

function makeItems(start: number, count: number) {
  return Array.from({ length: count }, (_, i) => ({
    id: `req-${start + i}`,
    channel: "share_link",
    contact: `+9665000000${String(start + i).padStart(2, "0")}`,
    contact_name: `Customer ${start + i}`,
    status: "clicked",
    sent_at: "2026-12-28T15:58:26Z",
    clicked_at: "2026-12-28T16:00:00Z",
    sent_via: "link",
    error: null,
    link: "https://example.com/r/abc",
  }));
}

beforeEach(() => {
  api.fetchReviewRequests.mockReset();
  api.fetchReviewRequests.mockImplementation(
    async (params: { limit: number; offset: number }) => ({
      items: makeItems(params.offset + 1, Math.min(params.limit, 30 - params.offset)),
      total: 30,
      counts: { clicked: 30 },
    }),
  );
});

afterEach(() => {
  cleanup();
});

describe("ReviewRequestLog", () => {
  it("uses the shared pagination: default page size, next page, and rows-per-page change", async () => {
    render(<ReviewRequestLog />);

    expect(await screen.findByText("Customer 1")).toBeInTheDocument();
    expect(api.fetchReviewRequests).toHaveBeenCalledWith(
      expect.objectContaining({ limit: 10, offset: 0 }),
    );
    expect(screen.getByTestId("table-pagination-summary")).toHaveTextContent(
      "Showing 1–10 of 30",
    );
    expect(screen.getByText("Page 1 of 3")).toBeInTheDocument();
    expect(screen.getAllByRole("row")).toHaveLength(11); // header + 10 rows

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() =>
      expect(api.fetchReviewRequests).toHaveBeenLastCalledWith(
        expect.objectContaining({ limit: 10, offset: 10 }),
      ),
    );
    expect(await screen.findByText("Customer 11")).toBeInTheDocument();
    expect(screen.getByTestId("table-pagination-summary")).toHaveTextContent(
      "Showing 11–20 of 30",
    );
    expect(screen.getByText("Page 2 of 3")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Rows per page"), {
      target: { value: "20" },
    });
    await waitFor(() =>
      expect(api.fetchReviewRequests).toHaveBeenLastCalledWith(
        expect.objectContaining({ limit: 20, offset: 0 }),
      ),
    );
    expect(screen.getByTestId("table-pagination-summary")).toHaveTextContent(
      "Showing 1–20 of 30",
    );
    expect(screen.getByText("Page 1 of 2")).toBeInTheDocument();
  });

  it("resets to page 1 when filtering by status", async () => {
    render(<ReviewRequestLog />);
    await screen.findByText("Customer 1");

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await screen.findByText("Customer 11");

    fireEvent.click(screen.getByRole("button", { name: /^failed/i }));
    await waitFor(() =>
      expect(api.fetchReviewRequests).toHaveBeenLastCalledWith(
        expect.objectContaining({ status: "failed", offset: 0 }),
      ),
    );
  });
});
