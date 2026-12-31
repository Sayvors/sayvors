import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import en from "@/lib/i18n/en";

const usage = vi.hoisted(() => ({ getUsageSummary: vi.fn() }));

vi.mock("@/lib/i18n/I18nProvider", () => ({
  useI18n: () => ({ t: en, locale: "en" }),
}));
vi.mock("@/lib/api-usage", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api-usage")>();
  return { ...actual, getUsageSummary: usage.getUsageSummary };
});

import UsagePage from "./page";

const summary = (days: number, drafted: number) => ({
  days,
  totals: { calls: drafted, prompt_tokens: 100, completion_tokens: 50, total_tokens: 150, avg_latency_ms: 20 },
  owner: { replies_drafted: drafted, reviews_analysed: drafted * 2, credit_used_cents: drafted * 10 },
  engineering: null,
  daily: [],
});

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0 } },
  });
  return render(
    <QueryClientProvider client={client}>
      <UsagePage />
    </QueryClientProvider>,
  );
}

afterEach(() => cleanup());

describe("UsagePage redraws", () => {
  it("keeps the current cards mounted while a new period refreshes", async () => {
    let resolveNext: ((value: ReturnType<typeof summary>) => void) | null = null;
    usage.getUsageSummary.mockImplementation((days: number) => {
      if (days === 30) return Promise.resolve(summary(30, 12));
      return new Promise((resolve) => {
        resolveNext = resolve;
      });
    });

    renderPage();
    expect(await screen.findByText("12")).toBeInTheDocument();
    expect(screen.getByText(en.usage.ownerTitle)).toBeInTheDocument();

    // Change to 7 days: previous numbers stay visible, no skeleton flash.
    fireEvent.click(screen.getByRole("button", { name: en.usage.daysN.replace("{n}", "7") }));
    expect(screen.getByText("12")).toBeInTheDocument();
    expect(screen.queryByText(en.usage.ownerTitle)).toBeInTheDocument();
    expect(usage.getUsageSummary).toHaveBeenCalledWith(7);

    // When the refresh resolves, numbers update in place.
    resolveNext!(summary(7, 5));
    await waitFor(() => expect(screen.getByText("5")).toBeInTheDocument());
    expect(screen.queryByText("12")).not.toBeInTheDocument();
  });
});
