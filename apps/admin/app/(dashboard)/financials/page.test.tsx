import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fetchFinancials, patchFinance } from "@/lib/admin-api";
import { fetchAdminWhatsAppSpend } from "@/lib/whatsapp-spend";
import FinancialsPage from "./page";

vi.mock("@/lib/admin-api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/admin-api")>()),
  fetchFinancials: vi.fn(),
  patchFinance: vi.fn(),
}));
vi.mock("@/lib/whatsapp-spend", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/whatsapp-spend")>()),
  fetchAdminWhatsAppSpend: vi.fn(),
}));

const mockFinancials = vi.mocked(fetchFinancials);
const mockPatch = vi.mocked(patchFinance);
const mockSpend = vi.mocked(fetchAdminWhatsAppSpend);

describe("FinancialsPage WhatsApp spend", () => {
  beforeEach(() => {
    mockFinancials.mockReset();
    mockPatch.mockReset();
    mockSpend.mockReset();
    mockFinancials.mockResolvedValue({
      month: "2026-11",
      items: [],
      total: 0,
      totals: {
        expected_revenue_cents: 0,
        collected_cents: 0,
        payments_cents: 0,
        recognized_cents: 0,
        infra_cost_micro: 0,
        margin_micro: 0,
        unpaid_count: 0,
      },
    });
    mockSpend.mockResolvedValue({ days: 30, items: [], total: 0, totals: [] });
  });

  afterEach(cleanup);

  it("mounts the WhatsApp spend panel alongside monthly financials", async () => {
    render(<FinancialsPage />);

    expect(await screen.findByRole("region", { name: "WhatsApp spend" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 1, name: "Financials" })).toBeInTheDocument();
    expect(mockSpend).toHaveBeenCalledWith(30);
  });

  it("offers received payments as a one-click suggestion", async () => {
    mockFinancials.mockResolvedValue({
      month: "2026-11",
      items: [
        {
          tenant_id: "tenant-1",
          email: "tenant@example.com",
          month: "2026-11",
          plan_slug: "pro",
          plan_name: "Pro",
          plan_price_cents: 10000,
          extra_cost_cents: 0,
          billed_cents: 10000,
          credits_used_cents: 0,
          actual_cost_micro: 0,
          payments_cents: 10000,
          recognized_cents: 5000,
          collected_cents: 0,
          status: "unpaid",
          adjustments: {},
          note: null,
        },
      ],
      total: 1,
      totals: {
        expected_revenue_cents: 10000,
        collected_cents: 0,
        payments_cents: 10000,
        recognized_cents: 5000,
        infra_cost_micro: 0,
        margin_micro: 100_000_000,
        unpaid_count: 1,
      },
    });
    mockPatch.mockResolvedValue({} as never);

    render(<FinancialsPage />);

    // The gap is visible before acting: received is not confirmed yet.
    // fmtDollars drops trailing zeros, so match the amount loosely.
    expect(await screen.findByText(/^\+\$100(\.00)? unconfirmed$/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Use received" }));

    await waitFor(() =>
      expect(mockPatch).toHaveBeenCalledWith("tenant-1", expect.any(String), {
        status: "paid",
        collected_cents: 10000,
      }),
    );
  });
});
