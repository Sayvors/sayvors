import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { apiFetch } from "@/lib/api-rag";
import en from "@/lib/i18n/en";
import TicketsPage from "./page";

vi.mock("@/lib/api-rag", () => ({ apiFetch: vi.fn() }));
vi.mock("@/lib/i18n/I18nProvider", () => ({
  useI18n: () => ({ locale: "en", t: en }),
}));

const mockedFetch = vi.mocked(apiFetch);

const TICKET = {
  id: "t1",
  tenant_id: "u1",
  channel_id: "ch1",
  source: "mention",
  source_ref: "p1",
  subject: "Order never arrived",
  body: "I ordered 2 hours ago and nothing came.",
  severity: "high",
  status: "open",
  sla_minutes: 240,
  sla_due_at: new Date(Date.now() - 3_600_000).toISOString(),
  overdue: true,
  first_response_at: null,
  resolved_at: null,
  assigned_to: null,
  resolution_note: null,
  created_at: new Date().toISOString(),
  updated_at: null,
};

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <TicketsPage />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  mockedFetch.mockImplementation(async (url: unknown, options?: unknown) => {
    const path = String(url);
    const method = (options as { method?: string } | undefined)?.method;
    if (path.includes("/tickets/stats")) {
      return { open: 1, overdue: 1, resolved_today: 0, by_severity: { high: 1 }, avg_first_response_minutes: 12 };
    }
    if (path.includes("/channels?limit=100")) {
      return { channels: [{ id: "ch1", display_name: "Jubail Branch", platform: "google_reviews" }] };
    }
    if (path.startsWith("/api/v1/tickets?") ) {
      return { items: [TICKET], total: 1 };
    }
    if (path.startsWith("/api/v1/analytics/issues")) {
      return { items: [], problem_items: [], held_out: {}, counts: {} };
    }
    if (path.startsWith("/api/v1/reviews/issues")) {
      return { issues: [], total: 0 };
    }
    if (path === "/api/v1/tickets/t1" && method === "PATCH") {
      return { ...TICKET, status: "acknowledged", first_response_at: new Date().toISOString() };
    }
    return {};
  });
});

afterEach(() => {
  cleanup();
  mockedFetch.mockReset();
});

describe("tickets page", () => {
  it("lists tickets with branch, severity and the overdue SLA", async () => {
    renderPage();

    expect(await screen.findByText("Order never arrived")).toBeInTheDocument();
    // Branch and severity also appear as filter options; the card renders them too.
    expect(screen.getAllByText("Jubail Branch").length).toBeGreaterThan(0);
    expect(screen.getAllByText("High").length).toBeGreaterThan(0);
    expect(screen.getByText(/Overdue by/)).toBeInTheDocument();
    // Stats strip reflects the queue.
    expect(screen.getByText("Overdue")).toBeInTheDocument();
    expect(screen.getByText("12m")).toBeInTheDocument();
  });

  it("acknowledging patches the ticket", async () => {
    renderPage();
    await screen.findByText("Order never arrived");

    fireEvent.click(screen.getByRole("button", { name: "Acknowledge" }));

    await waitFor(() =>
      expect(mockedFetch).toHaveBeenCalledWith(
        "/api/v1/tickets/t1",
        expect.objectContaining({
          method: "PATCH",
          body: JSON.stringify({ status: "acknowledged" }),
        }),
      ),
    );
  });

  it("shows the details, the original text and the resolution note", async () => {
    renderPage();
    const heading = await screen.findByText("Order never arrived");

    fireEvent.click(heading);

    expect(
      screen.getByText("I ordered 2 hours ago and nothing came."),
    ).toBeInTheDocument();
    expect(screen.getByPlaceholderText("What did you do about it?")).toBeInTheDocument();
  });
});
