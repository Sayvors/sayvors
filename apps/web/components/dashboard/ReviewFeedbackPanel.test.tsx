import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({ fetchReviewFeedback: vi.fn() }));

vi.mock("@/lib/api-analytics", () => api);
vi.mock("@/lib/use-feature", () => ({ useFeatureEnabled: () => true }));
vi.mock("@/lib/i18n/I18nProvider", async () => {
  const actual = await vi.importActual<typeof import("@/lib/i18n/I18nProvider")>(
    "@/lib/i18n/I18nProvider",
  );
  const en = await vi.importActual<typeof import("@/lib/i18n/en")>("@/lib/i18n/en");
  return { ...actual, useI18n: () => ({ locale: "en", dir: "ltr", t: en.default }) };
});

import ReviewFeedbackPanel from "./ReviewFeedbackPanel";

const LIST = {
  total: 2,
  summary: {
    total_responses: 2,
    feedback_count: 1,
    google_click_count: 1,
    average_rating: 3.5,
    rating_counts: { "1": 0, "2": 1, "3": 0, "4": 0, "5": 1 },
  },
  items: [
    {
      id: "resp-1",
      review_request_id: "req-1",
      rating: 2,
      feedback: "The flat white was cold and we waited twenty minutes.",
      contact: "+966500000001",
      contact_name: "Sara",
      channel_id: "chan-1",
      location_name: "Aster Coffee",
      created_at: "2026-12-22T10:00:00Z",
      feedback_submitted_at: "2026-12-22T10:01:00Z",
      google_clicked_at: null,
    },
    {
      id: "resp-2",
      review_request_id: "req-2",
      rating: 5,
      feedback: null,
      contact: "+966500000002",
      contact_name: "Omar",
      channel_id: "chan-1",
      location_name: "Aster Coffee",
      created_at: "2026-12-22T11:00:00Z",
      feedback_submitted_at: null,
      google_clicked_at: "2026-12-22T11:02:00Z",
    },
  ],
};

beforeEach(() => {
  vi.clearAllMocks();
  api.fetchReviewFeedback.mockResolvedValue(LIST);
});

afterEach(() => cleanup());

describe("ReviewFeedbackPanel", () => {
  it("renders the rating summary, decrypted private notes and Google handoffs", async () => {
    render(<ReviewFeedbackPanel />);
    expect(await screen.findByText("Customer feedback")).toBeInTheDocument();
    expect(await screen.findByText("3.5★")).toBeInTheDocument();
    expect(screen.getAllByText("2★").length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText("5★").length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("Sara")).toBeInTheDocument();
    expect(
      screen.getByText("The flat white was cold and we waited twenty minutes."),
    ).toBeInTheDocument();
    expect(screen.getByText("Omar")).toBeInTheDocument();
    expect(api.fetchReviewFeedback).toHaveBeenCalledWith({
      rating: undefined,
      limit: 25,
      offset: 0,
    });
  });

  it("passes the rating filter through to the API", async () => {
    render(<ReviewFeedbackPanel />);
    await screen.findByText("Customer feedback");
    const select = screen.getByLabelText("Filter feedback by rating");
    fireEvent.change(select, { target: { value: "2" } });
    await waitFor(() => {
      expect(api.fetchReviewFeedback).toHaveBeenLastCalledWith({
        rating: 2,
        limit: 25,
        offset: 0,
      });
    });
  });

  it("shows the empty state when no ratings exist", async () => {
    api.fetchReviewFeedback.mockResolvedValue({
      total: 0,
      summary: {
        total_responses: 0,
        feedback_count: 0,
        google_click_count: 0,
        average_rating: null,
        rating_counts: { "1": 0, "2": 0, "3": 0, "4": 0, "5": 0 },
      },
      items: [],
    });
    render(<ReviewFeedbackPanel />);
    expect(
      await screen.findByText(/no review page responses yet/i),
    ).toBeInTheDocument();
  });
});
