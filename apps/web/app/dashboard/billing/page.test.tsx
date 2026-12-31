import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import en from "@/lib/i18n/en";

const billing = vi.hoisted(() => ({
  getBudget: vi.fn(),
  listPaymentMethods: vi.fn(async () => []),
  addPaymentMethod: vi.fn(),
  removePaymentMethod: vi.fn(),
  setDefaultMethod: vi.fn(),
  tokenizeCard: vi.fn(),
}));

vi.mock("@/lib/i18n/I18nProvider", () => ({
  useI18n: () => ({ t: en, locale: "en" }),
}));
vi.mock("@/lib/api-billing", () => billing);
vi.mock("@/lib/api-profile", () => ({
  getProfile: vi.fn(async () => ({ plan: "free-trial" })),
}));
vi.mock("@/components/Breadcrumbs", () => ({
  default: () => <nav aria-label="breadcrumbs" />,
}));
vi.mock("@/components/LogoLoader", () => ({
  default: () => <div data-testid="logo-loader" />,
}));
vi.mock("next/link", () => ({
  default: ({ children, href }: { children: React.ReactNode; href: string }) => (
    <a href={href}>{children}</a>
  ),
}));

import BillingPage from "./page";

function renderPage(balanceCents: number) {
  billing.getBudget.mockResolvedValue({
    balance_cents: balanceCents,
    balance_dollars: balanceCents / 100,
    credits_per_usd: 1000,
    held_cents: 0,
    committed_cents: 0,
  });
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0 } },
  });
  return render(
    <QueryClientProvider client={client}>
      <BillingPage />
    </QueryClientProvider>,
  );
}

afterEach(() => cleanup());

describe("BillingPage plain copy", () => {
  it("explains SC next to the balance and states what credits buy", async () => {
    renderPage(1000);
    expect(await screen.findByText(/SC means Sayvors Credits/)).toBeInTheDocument();
    expect(screen.getByText(en.dashboard.billing.ledgerDesc)).toBeInTheDocument();
    expect(screen.getByText(/AI credits left/i)).toBeInTheDocument();
    expect(screen.queryByText(/Postgres|Redis|contact support/i)).not.toBeInTheDocument();
  });

  it("shows a low-balance notice without an unsupported support contact", async () => {
    renderPage(50);
    expect(await screen.findByText(en.dashboard.billing.lowBalance)).toBeInTheDocument();
    expect(screen.queryByText(/contact support/i)).not.toBeInTheDocument();
  });
});
