import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import en from "@/lib/i18n/en";

const api = vi.hoisted(() => ({ apiFetch: vi.fn() }));
const analytics = vi.hoisted(() => ({
  approveReply: vi.fn(async () => ({})),
  rejectReply: vi.fn(async () => ({})),
  editReply: vi.fn(async () => ({})),
  generateReply: vi.fn(async () => ({})),
  regenerateReply: vi.fn(async () => ({})),
  correctReviewMeaning: vi.fn(async () => ({})),
}));

vi.mock("@/lib/api-rag", () => api);
vi.mock("@/lib/api-analytics", () => analytics);
vi.mock("@/lib/i18n/I18nProvider", () => ({
  useI18n: () => ({ t: en, locale: "en", dir: "ltr" }),
}));

import ApprovalsPage from "./page";

function item(status: string) {
  return {
    id: "req-1",
    kind: "services_update",
    kind_label: "Update services",
    status,
    target: { channel_id: "ch-1" },
    title: "Update services",
    text: "Add Catering",
    sections: [],
    citations: [],
    warnings: [],
    reviewer_note: null,
    editable: false,
    can_decide: status === "pending",
    created_at: "2026-12-21T08:00:00Z",
    updated_at: "2026-12-21T08:00:00Z",
    decided_at: null,
    decided_by: null,
    decision_note: null,
    executed_at: null,
    execution_kind: "services_update",
    executable: true,
    will_execute: status === "pending",
    execution_attempts: 0,
    result_ref: null,
    error: null,
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  api.apiFetch.mockImplementation(async (path: string, init?: RequestInit) => {
    if (init?.method === "POST") {
      return {
        request: item("queued"),
        executed: false,
        queued: true,
        message: "Approved and queued for background execution.",
      };
    }
    if (path.includes("status=decided")) {
      return { items: [item("queued")], next_cursor: null };
    }
    if (path.startsWith("/api/v1/mcp/approvals")) {
      return { items: [item("pending")], next_cursor: null };
    }
    if (path === "/api/v1/channels?limit=100") {
      return { channels: [{ id: "ch-1", display_name: "Riyadh Branch" }] };
    }
    if (path.startsWith("/api/v1/analytics/reviews/insights")) {
      return {
        items: [
          { id: "ins-1", review_id: "rev-1", channel_id: "ch-1", rating: 2, review_text: "Slow service", reviewer_name: "Sara", created_at: "2026-12-30T10:00:00+00:00", meaning: { needs_human: true } },
          { id: "ins-2", review_id: "rev-2", channel_id: "ch-1", rating: 5, review_text: "Lovely", reviewer_name: "Omar", created_at: "2026-12-30T09:00:00+00:00", meaning: { needs_human: true } },
        ],
      };
    }
    if (path.includes("status=pending_approval")) {
      return { replies: [{ id: "reply-1", review_id: "rev-1", channel_id: "ch-1", reply_text: "Sorry for the wait", created_at: "2026-12-30T10:05:00+00:00" }] };
    }
    if (path.includes("status=failed")) {
      return { replies: [{ id: "reply-2", review_id: "rev-3", channel_id: "ch-1", reply_text: "", created_at: "2026-12-30T08:00:00+00:00" }] };
    }
    return {};
  });
});

afterEach(() => cleanup());

describe("ApprovalsPage async execution states", () => {
  it("approves into the queued state and moves to the Approved lifecycle tab", async () => {
    render(<ApprovalsPage />);
    const approve = await screen.findByRole("button", {
      name: "Approve & execute",
    });
    fireEvent.click(approve);
    await waitFor(() => {
      expect(api.apiFetch).toHaveBeenCalledWith(
        "/api/v1/mcp/approvals?status=decided&limit=10&offset=0",
      );
    });
    expect(await screen.findByText("Queued")).toBeTruthy();
    expect(
      screen.getByText(
        "Queued for background execution. This page refreshes automatically until it finishes.",
      ),
    ).toBeTruthy();
  });
});

describe("Unified review decisions", () => {
  it("merges AI drafts and low-confidence reviews into one card per review", async () => {
    render(<ApprovalsPage />);
    expect(await screen.findByText("Review decisions (3)")).toBeInTheDocument();
    expect(screen.getByText("Slow service")).toBeInTheDocument();
    expect(screen.getByText("Lovely")).toBeInTheDocument();
    expect(screen.getByDisplayValue("Sorry for the wait")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Approve & publish" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Generate draft" })).toBeInTheDocument();
    expect(screen.getByText("Reply is not published")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Regenerate draft" })).toBeInTheDocument();
  });

  it("publishes an approved review draft through the review API", async () => {
    render(<ApprovalsPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Approve & publish" }));
    await waitFor(() =>
      expect(analytics.approveReply).toHaveBeenCalledWith("ch-1", "reply-1"),
    );
  });

  it("filters to review decisions only", async () => {
    render(<ApprovalsPage />);
    await screen.findByText("Review decisions (3)");
    fireEvent.change(screen.getByRole("combobox", { name: "All decisions" }), {
      target: { value: "reviews" },
    });
    expect(screen.queryByRole("button", { name: "Approve & execute" })).not.toBeInTheDocument();
  });

  it("filters to needs-human reviews inside Approvals", async () => {
    render(<ApprovalsPage />);
    await screen.findByText("Review decisions (3)");
    fireEvent.change(screen.getByRole("combobox", { name: "All decisions" }), {
      target: { value: "needs_human" },
    });
    expect(screen.getByText("Review decisions (1)")).toBeInTheDocument();
    expect(screen.getByText("Lovely")).toBeInTheDocument();
    expect(screen.queryByText("Slow service")).not.toBeInTheDocument();
  });
});

describe("Approvals pagination", () => {
  it("paginates AI actions with offset/limit and the shared pagination control", async () => {
    api.apiFetch.mockImplementation(async (path: string, init?: RequestInit) => {
      if (path.startsWith("/api/v1/mcp/approvals")) {
        return { items: [item("pending")], total: 25, next_cursor: null };
      }
      if (path === "/api/v1/channels?limit=100") return { channels: [] };
      if (path.startsWith("/api/v1/analytics/reviews/insights")) return { items: [] };
      if (String(path).includes("status=pending_approval") || String(path).includes("status=failed")) return { replies: [] };
      return {};
    });
    render(<ApprovalsPage />);
    expect(await screen.findByTestId("table-pagination-summary")).toHaveTextContent(
      "Showing 1–10 of 25",
    );
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() =>
      expect(api.apiFetch).toHaveBeenCalledWith(
        "/api/v1/mcp/approvals?status=pending&limit=10&offset=10",
      ),
    );
  });
});

describe("Review decision filters", () => {
  it("does not list low-confidence reviews that already have a posted reply", async () => {
    api.apiFetch.mockImplementation(async (path: string) => {
      if (path.startsWith("/api/v1/mcp/approvals")) {
        return { items: [], total: 0, next_cursor: null };
      }
      if (path === "/api/v1/channels?limit=100") {
        return { channels: [{ id: "ch-1", display_name: "Riyadh Branch" }] };
      }
      if (path.startsWith("/api/v1/analytics/reviews/insights")) {
        return {
          items: [
            { id: "ins-answered", review_id: "rev-answered", channel_id: "ch-1", rating: 4, reviewer_name: "Nouf", review_text: "Great coffee", created_at: "2026-12-30T10:00:00+00:00", meaning: { needs_human: true } },
            { id: "ins-open", review_id: "rev-open", channel_id: "ch-1", rating: 5, reviewer_name: "Omar", review_text: "Good food", created_at: "2026-12-30T09:00:00+00:00", meaning: { needs_human: true } },
          ],
        };
      }
      if (path.includes("status=posted")) {
        return { replies: [{ id: "rep-posted", review_id: "rev-answered", channel_id: "ch-1", reply_text: "Thanks!", created_at: "2026-12-30T10:05:00+00:00", status: "posted" }] };
      }
      if (path.includes("status=pending_approval") || path.includes("status=failed")) {
        return { replies: [] };
      }
      return [];
    });
    render(<ApprovalsPage />);
    expect(await screen.findByText("Review decisions (1)")).toBeInTheDocument();
    expect(screen.getByText("Good food")).toBeInTheDocument();
    expect(screen.queryByText("Great coffee")).not.toBeInTheDocument();
  });
});
