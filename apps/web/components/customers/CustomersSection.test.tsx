import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import type { ComponentProps } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import en from "@/lib/i18n/en";

const state = vi.hoisted(() => ({ search: "tab=inbox&view=reviews" }));

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(state.search),
}));
vi.mock("next/link", () => ({
  default: ({ href, children, ...props }: ComponentProps<"a">) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));
vi.mock("@/lib/i18n/I18nProvider", () => ({
  useI18n: () => ({ t: en, locale: "en" }),
}));
vi.mock("@/lib/api-billing", () => ({
  getEntitlements: vi.fn(async () => ({ features: {} })),
}));
vi.mock("@/components/LogoLoader", () => ({ default: () => null }));
vi.mock("@/components/dashboard/CustomersTable", () => ({
  default: () => <div data-testid="customers-table" />,
}));
vi.mock("@/components/leads/LeadsBoard", () => ({
  default: () => <div data-testid="leads-board" />,
}));
vi.mock("@/components/dashboard/ReviewFeedbackPanel", () => ({
  default: () => <div data-testid="feedback-panel" />,
}));
vi.mock("@/components/analytics/CampaignsSection", () => ({
  default: () => <div data-testid="campaigns" />,
}));
vi.mock("@/components/dashboard/ReviewRequestLog", () => ({
  default: () => <div data-testid="request-log" />,
}));
vi.mock("@/components/dashboard/AskForReview", () => ({
  default: () => <div data-testid="ask-for-review" />,
}));
vi.mock("@/components/dashboard/BulkReviewRequests", () => ({
  default: () => <div data-testid="bulk-requests" />,
}));
vi.mock("@/components/dashboard/QRCodeGenerator", () => ({
  default: () => <div data-testid="qr-code" />,
}));
vi.mock("@/app/dashboard/inbox/InboxView", () => ({
  default: () => <div data-testid="inbox-view" />,
}));
vi.mock("@/app/dashboard/reviews/page", () => ({
  default: () => <div data-testid="reviews-page" />,
}));
vi.mock("@/app/dashboard/approvals/page", () => ({
  default: () => <div data-testid="approvals-page" />,
}));
vi.mock("@/app/dashboard/tickets/page", () => ({
  default: () => <div data-testid="tickets-page" />,
}));
vi.mock("@/app/dashboard/outbox/page", () => ({
  default: () => <div data-testid="outbox-page" />,
}));

import CustomersSection from "./CustomersSection";

function renderSection() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0 } },
  });
  return render(
    <QueryClientProvider client={client}>
      <CustomersSection />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  state.search = "tab=inbox&view=reviews";
});

afterEach(() => {
  cleanup();
});

describe("CustomersSection layout", () => {
  it("gives the embedded ReviewsPage a full-height box so its inner scroller works", async () => {
    renderSection();
    const reviews = await screen.findByTestId("reviews-page");
    const wrapper = reviews.parentElement;
    expect(wrapper).not.toBeNull();
    expect(wrapper!.className).toContain("h-full");
    expect(wrapper!.className).toContain("overflow-hidden");
    expect(wrapper!.className).not.toContain("flex-1");
  });

  it("insets the inbox sub-navigation bar from the sidebar", async () => {
    renderSection();
    await screen.findByTestId("reviews-page");
    const subnav = screen
      .getByRole("link", { name: en.ia.inboxSources.all })
      .parentElement;
    expect(subnav?.className).toContain("mx-4");
    expect(subnav?.className).toContain("sm:mx-6");
    expect(subnav?.className).toContain("rounded-[8px]");
  });

  it("gives the review requests tab a full-height scroll container", async () => {
    state.search = "tab=reviewRequests";
    renderSection();
    const campaigns = await screen.findByTestId("campaigns");
    const scroller = campaigns.parentElement?.parentElement;
    expect(scroller?.className).toContain("h-full");
    expect(scroller?.className).toContain("overflow-y-auto");
    expect(scroller?.className).not.toContain("flex-1");
    // Content fills the section width so it aligns with the Customers header,
    // instead of sitting in a narrower centred column far from the sidebar.
    expect(campaigns.parentElement?.className).toContain("w-full");
    expect(campaigns.parentElement?.className).not.toContain("max-w-[1200px]");
  });

  it("gives customers & leads and feedback full-height wrappers too", async () => {
    state.search = "tab=customersLeads";
    const first = renderSection();
    expect((await screen.findByTestId("customers-table")).parentElement?.parentElement?.className)
      .toContain("h-full");
    first.unmount();

    state.search = "tab=inbox&view=customer-feedback";
    renderSection();
    const feedbackWrapper = (await screen.findByTestId("feedback-panel")).parentElement;
    expect(feedbackWrapper?.className).toContain("h-full");
    expect(feedbackWrapper?.className).toContain("p-4");
    expect(feedbackWrapper?.className).toContain("sm:p-6");
  });
});
