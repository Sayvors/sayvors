import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const state = vi.hoisted(() => ({
  search: "",
  fetch: vi.fn(async (url: string) => {
    if (url.startsWith("/api/v1/mcp/approvals")) return { items: [], next_cursor: null };
    if (url === "/api/v1/channels?limit=100") {
      return { channels: [{ id: "ch-1", display_name: "Riyadh Branch" }] };
    }
    if (url.startsWith("/api/v1/analytics/reviews/insights")) {
      return {
        items: [
          { id: "ins-1", review_id: "rev-1", channel_id: "ch-1", rating: 2, review_text: "Slow service", reviewer_name: "Sara", created_at: "2026-12-30T10:00:00+00:00", meaning: { needs_human: true } },
          { id: "ins-2", review_id: "rev-2", channel_id: "ch-1", rating: 5, review_text: "Lovely", reviewer_name: "Omar", created_at: "2026-12-30T09:00:00+00:00", meaning: { needs_human: true } },
        ],
      };
    }
    if (url.includes("status=pending_approval")) {
      return { replies: [{ id: "reply-1", review_id: "rev-1", channel_id: "ch-1", reply_text: "Sorry for the wait", created_at: "2026-12-30T10:05:00+00:00" }] };
    }
    return {};
  }),
}));

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(state.search),
}));
vi.mock("@/lib/i18n/I18nProvider", () => ({
  useI18n: () => ({ locale: "en" }),
}));
vi.mock("@/lib/api-rag", () => ({ apiFetch: state.fetch }));
vi.mock("@/lib/api-analytics", () => ({
  approveReply: vi.fn(async () => ({})),
  rejectReply: vi.fn(async () => ({})),
  editReply: vi.fn(async () => ({})),
  generateReply: vi.fn(async () => ({})),
  correctReviewMeaning: vi.fn(async () => ({})),
}));

import ApprovalsPage from "./page";

beforeEach(() => {
  state.search = "";
  state.fetch.mockClear();
});
afterEach(() => cleanup());

describe("Unified approvals", () => {
  it("shows one card per review, merging AI drafts and low-confidence reviews", async () => {
    render(<ApprovalsPage />);
    expect(await screen.findByText("Review decisions (2)")).toBeInTheDocument();
    expect(screen.getByText("Slow service")).toBeInTheDocument();
    expect(screen.getByText("Lovely")).toBeInTheDocument();
    expect(screen.getByDisplayValue("Sorry for the wait")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Approve & publish" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Generate draft" })).toBeInTheDocument();
  });

  it("filters to review decisions only", async () => {
    render(<ApprovalsPage />);
    await screen.findByText("Review decisions (2)");
    fireEvent.change(screen.getByRole("combobox", { name: "All decisions" }), {
      target: { value: "reviews" },
    });
    expect(screen.getByText("Review decisions (2)")).toBeInTheDocument();
    await waitFor(() =>
      expect(screen.queryByRole("combobox", { name: "All decisions" })).toHaveValue("reviews"),
    );
  });
});
