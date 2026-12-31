import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import type { ComponentProps } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import en from "@/lib/i18n/en";

const state = vi.hoisted(() => ({
  search: "tab=inbox&view=reviews",
  replace: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(state.search),
  useRouter: () => ({ replace: state.replace }),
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
vi.mock("@/components/dashboard/ReviewFeedbackPanel", () => ({
  default: () => <div data-testid="feedback-panel" />,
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
  state.replace.mockClear();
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

  it("merges the Customers navigation into one left-aligned inbox header and hides Outbox", async () => {
    renderSection();
    await screen.findByTestId("reviews-page");
    const nav = screen.getByRole("navigation", { name: en.ia.sections.customers });
    expect(nav.className).toContain("w-fit");
    expect(nav.className).not.toContain("justify-end");
    expect(nav.className).toContain("rounded-[8px]");
    for (const label of [
      en.ia.inboxSources.all,
      en.ia.inboxSources.reviews,
      en.ia.inboxSources.feedback,
      en.ia.inboxSources.approvals,
      en.ia.inboxSources.tickets,
      en.ia.inboxSources.contacts,
    ]) {
      expect(screen.getByRole("link", { name: label })).toBeInTheDocument();
    }
    expect(screen.queryByRole("link", { name: en.ia.inboxSources.outbox })).not.toBeInTheDocument();
    expect(screen.queryByRole("tablist", { name: en.ia.sections.customers })).not.toBeInTheDocument();
  });

  it("redirects legacy review requests bookmarks to Growth", async () => {
    state.search = "tab=reviewRequests";
    renderSection();
    await screen.findByRole("navigation", { name: en.ia.sections.customers });
    expect(state.replace).toHaveBeenCalledWith("/dashboard/growth?tab=reviewRequests");
  });

  it("redirects legacy pipeline bookmarks to the inbox Leads filter", async () => {
    state.search = "tab=customersLeads&view=pipeline";
    renderSection();
    await screen.findByRole("navigation", { name: en.ia.sections.customers });
    expect(state.replace).toHaveBeenCalledWith(
      "/dashboard/customers?tab=inbox&filter=leads",
    );
  });

  it("gives customers & feedback full-height wrappers too", async () => {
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
