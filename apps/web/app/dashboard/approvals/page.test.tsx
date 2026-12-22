import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({ apiFetch: vi.fn() }));

vi.mock("@/lib/api-rag", () => api);
vi.mock("@/lib/i18n/I18nProvider", () => ({
  useI18n: () => ({ locale: "en", dir: "ltr" }),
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
    return { items: [item("pending")], next_cursor: null };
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
        "/api/v1/mcp/approvals?status=decided&limit=50",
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
