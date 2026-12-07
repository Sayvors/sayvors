import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/billing-api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/billing-api")>()),
  fetchTenantBilling: vi.fn(),
  fetchSubscriptionDetail: vi.fn(),
}));

import { fetchSubscriptionDetail, fetchTenantBilling } from "@/lib/billing-api";
import TenantMoneyDrawer from "./TenantMoneyDrawer";

const mockBilling = vi.mocked(fetchTenantBilling);
const mockDetail = vi.mocked(fetchSubscriptionDetail);

describe("TenantMoneyDrawer", () => {
  beforeEach(() => {
    mockBilling.mockReset();
    mockDetail.mockReset();
    mockBilling.mockResolvedValue({
      tenant_id: "tenant-1",
      email: "tenant@example.com",
      plan: "enterprise",
      balance_cents: 2000,
      held_cents: 100,
      total_cents: 2100,
      status: "ok",
      holds: [],
      ledger: [
        {
          id: "e1",
          kind: "credit_adjust",
          status: "posted",
          amount_cents: 2000,
          reserved_cents: 0,
          balance_after_cents: 2000,
          model_id: null,
          prompt_tokens: 0,
          completion_tokens: 0,
          idempotency_key: null,
          expires_at: null,
          settled_at: null,
          note: "allowance",
          created_at: "2026-12-07T10:00:00Z",
        },
      ],
    } as never);
    mockDetail.mockResolvedValue({
      tenant_id: "tenant-1",
      email: "tenant@example.com",
      plan_slug: "enterprise",
      plan_name: "Enterprise",
      plan_price_cents: 0,
      plan_included_credit_cents: 0,
      features: {},
      subscription: {
        id: "sub-1",
        tenant_id: "tenant-1",
        plan_id: "plan-1",
        status: "active",
        credit_allowance_cents: 2000,
      },
      terms: [],
      active_term: {
        id: "term-1",
        tenant_id: "tenant-1",
        plan_slug: "enterprise",
        plan_name: "Enterprise",
        months: 6,
        amount_cents: 400000,
        monthly_amount_cents: 66666,
        credit_allowance_cents: 2000,
        period_start: "2026-12-07T00:00:00Z",
        period_end: "2027-06-07T00:00:00Z",
        payment_method: "wire",
        payment_reference: null,
        note: null,
        created_by: "admin",
        created_at: "2026-12-07T00:00:00Z",
      },
      grace_days: 3,
      snapshots: [
        {
          id: "s1",
          term_id: "term-1",
          month_start: "2026-12-07T00:00:00Z",
          month_end: "2027-01-07T00:00:00Z",
          allowance_cents: 2000,
          spent_cents: 500,
          leftover_cents: 0,
          balance_after_cents: 1500,
        },
      ],
    } as never);
  });

  afterEach(cleanup);

  it("shows wallet, term and allowance for one tenant", async () => {
    render(<TenantMoneyDrawer tenantId="tenant-1" onClose={() => {}} />);

    // $20.00 is both the wallet balance and the monthly allowance.
    expect((await screen.findAllByText("$20.00")).length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText("$21.00")).toBeInTheDocument();
    expect(screen.getByText("6 months · Enterprise")).toBeInTheDocument();
    expect(screen.getByText("20,000")).toBeInTheDocument();
    expect(mockBilling).toHaveBeenCalledWith("tenant-1");
    expect(mockDetail).toHaveBeenCalledWith("tenant-1");
  });

  it("closes with the button and Escape", async () => {
    const onClose = vi.fn();
    const user = userEvent.setup();
    render(<TenantMoneyDrawer tenantId="tenant-1" onClose={onClose} />);

    await screen.findByText("6 months · Enterprise");
    await user.click(screen.getByRole("button", { name: "Close" }));
    expect(onClose).toHaveBeenCalledTimes(1);

    await user.keyboard("{Escape}");
    expect(onClose).toHaveBeenCalledTimes(2);
  });
});
