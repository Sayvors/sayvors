import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import ar from "@/lib/i18n/ar";
import en from "@/lib/i18n/en";

const state = vi.hoisted(() => ({
  locale: "en" as "en" | "ar",
  push: vi.fn(),
}));

const api = vi.hoisted(() => ({
  apiFetch: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: state.push }),
}));
vi.mock("@/lib/api-rag", () => ({ apiFetch: api.apiFetch }));
vi.mock("@/lib/i18n/I18nProvider", async () => {
  const enMod = await vi.importActual<typeof import("@/lib/i18n/en")>("@/lib/i18n/en");
  const arMod = await vi.importActual<typeof import("@/lib/i18n/ar")>("@/lib/i18n/ar");
  return {
    useI18n: () => ({
      locale: state.locale,
      t: state.locale === "ar" ? arMod.default : enMod.default,
    }),
  };
});

import SearchPalette from "./SearchPalette";

function tFor(locale: "en" | "ar") {
  return locale === "ar" ? ar : en;
}

function options(): HTMLElement[] {
  return screen.queryAllByRole("option");
}

function optionContaining(...parts: string[]): HTMLElement {
  const found = options().find((option) =>
    parts.every((part) => (option.textContent || "").includes(part)),
  );
  if (!found) {
    throw new Error(
      `No option containing ${JSON.stringify(parts)}. Options: ${options()
        .map((o) => o.textContent)
        .join(" | ")}`,
    );
  }
  return found;
}

async function typeQuery(value: string) {
  fireEvent.change(screen.getByRole("combobox"), { target: { value } });
}

beforeEach(() => {
  vi.clearAllMocks();
  state.locale = "en";
  api.apiFetch.mockImplementation(async (url: string) => {
    if (url === "/api/v1/locations") {
      return [{ id: "loc-1", name: "Olaya Branch", address: "Riyadh" }];
    }
    if (url.startsWith("/api/v1/customers")) {
      return {
        customers: [
          { display_name: "Sara Ahmed", channel_id: "ch-1", key: "key-1" },
          { username: "@only_handle" },
        ],
      };
    }
    if (url.startsWith("/api/v1/tickets")) {
      return { items: [{ id: "t-1", subject: "Cold food", status: "open" }] };
    }
    return {};
  });
});

afterEach(() => {
  cleanup();
});

describe("SearchPalette", () => {
  it("finds sections, tabs, features, settings, branches, customers and tickets", async () => {
    render(<SearchPalette onClose={vi.fn()} />);

    expect(screen.getByRole("dialog", { name: en.header.searchLabel })).toBeInTheDocument();
    await waitFor(() => expect(api.apiFetch).toHaveBeenCalledTimes(3));

    // Dynamic destinations load alongside the static IA destinations.
    await screen.findByText("Olaya Branch");
    expect(optionContaining("Olaya Branch", "Riyadh")).toBeInTheDocument();
    expect(optionContaining("Sara Ahmed", en.ia.search.kinds.customers)).toBeInTheDocument();
    expect(
      optionContaining("Cold food", en.reviews.tickets.status.open),
    ).toBeInTheDocument();
    // Customers without a display name fall back to username.
    expect(optionContaining("@only_handle")).toBeInTheDocument();

    // Every section, tab, key feature and settings surface is indexed.
    for (const section of Object.values(en.ia.sections)) {
      expect(optionContaining(section)).toBeInTheDocument();
    }
    expect(optionContaining("Customers — Inbox")).toBeInTheDocument();
    expect(optionContaining("Protection — Scanning & monitoring")).toBeInTheDocument();
    expect(optionContaining("Reports — Monthly report")).toBeInTheDocument();
    expect(optionContaining("Settings — Connections")).toBeInTheDocument();
    expect(optionContaining("Settings — AI & automations")).toBeInTheDocument();
    expect(optionContaining("Settings — Plan & billing")).toBeInTheDocument();
    expect(optionContaining("Google verification", "Settings · Connections")).toBeInTheDocument();
    expect(optionContaining("API & MCP", "Settings · Connections")).toBeInTheDocument();
    expect(optionContaining("Brand knowledge", "Settings · AI & automations")).toBeInTheDocument();
    expect(optionContaining("Knowledge base", "Settings · AI & automations")).toBeInTheDocument();
    expect(optionContaining("Foodics POS", "Settings · Connections")).toBeInTheDocument();
    expect(optionContaining("Review topics", "Reports · Monthly report")).toBeInTheDocument();
    expect(optionContaining("Employee mentions", "Reports · Monthly report")).toBeInTheDocument();
    expect(optionContaining("Plans & pricing", "Settings · Plan & billing")).toBeInTheDocument();
    expect(optionContaining("Help & guides", en.ia.search.kinds.actions)).toBeInTheDocument();
    expect(optionContaining("Notifications", en.ia.search.kinds.actions)).toBeInTheDocument();

    // Canonical rows are not duplicated when a feature label is folded into a tab.
    await typeQuery("Review requests & campaigns");
    expect(options()).toHaveLength(1);
    expect(options()[0].textContent).toContain("Customers — Review requests");
  });

  it("navigates to a section, tab, feature, setting and dynamic record with preserved params", async () => {
    const push = state.push;
    render(<SearchPalette onClose={vi.fn()} />);
    await screen.findByText("Olaya Branch");

    await typeQuery("Branches");
    fireEvent.click(optionContaining("Branches", en.ia.search.kinds.sections));
    expect(push).toHaveBeenLastCalledWith("/dashboard/branches");

    await typeQuery("Monthly report");
    fireEvent.click(optionContaining("Reports — Monthly report"));
    expect(push).toHaveBeenLastCalledWith("/dashboard/reports?tab=monthlyReport");

    await typeQuery("Brand protection scanning");
    fireEvent.click(optionContaining("Protection — Scanning & monitoring"));
    expect(push).toHaveBeenLastCalledWith("/dashboard/protection?tab=scanningMonitoring");

    await typeQuery("Connections");
    fireEvent.click(optionContaining("Settings — Connections"));
    expect(push).toHaveBeenLastCalledWith("/dashboard/settings?tab=connections");

    await typeQuery("Google verification");
    fireEvent.click(optionContaining("Google verification"));
    expect(push).toHaveBeenLastCalledWith(
      "/dashboard/settings?tab=connections&view=verification",
    );

    await typeQuery("Review topics");
    fireEvent.click(optionContaining("Review topics", "Reports · Monthly report"));
    expect(push).toHaveBeenLastCalledWith(
      "/dashboard/reports?tab=monthlyReport&section=review-topics",
    );

    await typeQuery("Employee mentions");
    fireEvent.click(optionContaining("Employee mentions", "Reports · Monthly report"));
    expect(push).toHaveBeenLastCalledWith(
      "/dashboard/reports?tab=monthlyReport&section=employee-mentions",
    );

    await typeQuery("Foodics POS");
    fireEvent.click(optionContaining("Foodics POS", "Settings · Connections"));
    expect(push).toHaveBeenLastCalledWith(
      "/dashboard/settings?tab=connections&channel=foodics",
    );

    await typeQuery("Foodics menu");
    fireEvent.click(optionContaining("Foodics menu & products", "Growth · Content"));
    expect(push).toHaveBeenLastCalledWith("/dashboard/growth?tab=content&view=foodics");

    await typeQuery("Foodics analytics");
    fireEvent.click(optionContaining("Foodics analytics", "Growth · Performance"));
    expect(push).toHaveBeenLastCalledWith("/dashboard/growth?tab=performance&view=foodics");

    await typeQuery("Olaya");
    fireEvent.click(optionContaining("Olaya Branch"));
    expect(push).toHaveBeenLastCalledWith(
      "/dashboard/branches?tab=allBranches&branch=loc-1",
    );

    await typeQuery("Sara");
    fireEvent.click(optionContaining("Sara Ahmed"));
    expect(push).toHaveBeenLastCalledWith(
      "/dashboard/customers?tab=customersLeads&view=contacts&q=Sara%20Ahmed&customer_channel=ch-1&customer_key=key-1",
    );

    await typeQuery("Cold food");
    fireEvent.click(optionContaining("Cold food"));
    expect(push).toHaveBeenLastCalledWith(
      "/dashboard/customers?tab=inbox&view=tickets&status=all&ticket=t-1",
    );
  });

  it("supports keyboard navigation, Enter to open and Escape to close", async () => {
    const onClose = vi.fn();
    render(<SearchPalette onClose={onClose} />);
    await screen.findByText("Olaya Branch");
    const input = screen.getByRole("combobox");

    await typeQuery("Review topics");
    expect(options()).toHaveLength(1);
    expect(options()[0]).toHaveAttribute("aria-selected", "true");
    fireEvent.keyDown(input, { key: "Enter" });
    expect(state.push).toHaveBeenCalledWith(
      "/dashboard/reports?tab=monthlyReport&section=review-topics",
    );
    expect(onClose).toHaveBeenCalledTimes(1);

    fireEvent.keyDown(input, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(2);

    await typeQuery("No such destination xyz");
    expect(screen.getByText(en.ia.noMatches)).toBeInTheDocument();
  });

  it("renders Arabic labels, kinds, keywords and dynamic fallbacks in parity", async () => {
    state.locale = "ar";
    render(<SearchPalette onClose={vi.fn()} />);
    await screen.findByText("Olaya Branch");

    expect(screen.getByRole("dialog", { name: ar.header.searchLabel })).toBeInTheDocument();
    expect(screen.getByText(ar.ia.search.footer.navigate)).toBeInTheDocument();
    expect(optionContaining(ar.ia.sections.protection, ar.ia.search.kinds.sections)).toBeInTheDocument();
    expect(
      optionContaining(ar.ia.features.verification, `${ar.ia.sections.settings} · ${ar.ia.tabs.connections}`),
    ).toBeInTheDocument();
    expect(optionContaining(ar.ia.features.memory, `${ar.ia.sections.settings} · ${ar.ia.tabs.aiAutomations}`)).toBeInTheDocument();
    expect(optionContaining(ar.reviews.tickets.status.open)).toBeInTheDocument();
    expect(optionContaining("Sara Ahmed", ar.ia.search.kinds.customers)).toBeInTheDocument();

    await typeQuery(ar.ia.features.reviewTopics);
    fireEvent.click(optionContaining(ar.ia.features.reviewTopics));
    expect(state.push).toHaveBeenCalledWith(
      "/dashboard/reports?tab=monthlyReport&section=review-topics",
    );

    await typeQuery(ar.ia.sections.protection);
    fireEvent.click(optionContaining(ar.ia.sections.protection, ar.ia.search.kinds.sections));
    expect(state.push).toHaveBeenCalledWith("/dashboard/protection");

    await typeQuery("لا يوجد شيء هنا");
    expect(screen.getByText(ar.ia.noMatches)).toBeInTheDocument();
  });
});
