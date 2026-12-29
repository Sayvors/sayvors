import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ComponentProps } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import ar from "@/lib/i18n/ar";
import en from "@/lib/i18n/en";
import { GUARD_ALERTS_CHANGED_EVENT } from "@/lib/guard-alerts-events";

const state = vi.hoisted(() => ({
  locale: "en" as "en" | "ar",
}));
const api = vi.hoisted(() => ({ apiFetch: vi.fn() }));

vi.mock("next/link", () => ({
  default: ({ href, children, ...props }: ComponentProps<"a">) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));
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
vi.mock("@/lib/api-rag", () => ({ apiFetch: api.apiFetch }));

import GuardAlertsCases from "./GuardAlertsCases";

const ALERTS = [
  {
    id: "alert-fake",
    alert_type: "FAKE_LISTING",
    status: "OPEN",
    place_id: "ChIJfake",
    channel_id: null,
    listing_name: "Sayvors Fake Branch",
    address: "Riyadh, SA",
    google_maps_uri: "https://maps.google.com/?cid=1",
    website_url: null,
    report_url: "https://support.google.com",
    detected_value: {},
    expected_value: {},
    severity: "high",
    confidence: 0.9,
    source: "google_places",
    source_keyword: "sayvors",
    first_seen_at: "2026-12-28T10:00:00Z",
    last_seen_at: "2026-12-28T10:00:00Z",
    reported_at: null,
    resolved_at: null,
    notes: null,
    case_id: null,
    outcome: null,
  },
  {
    id: "alert-tamper",
    alert_type: "DATA_TAMPERED",
    status: "RESOLVED",
    place_id: "ChIJbranch",
    channel_id: "ch-1",
    listing_name: "Sayvors Company Branch-Malaz",
    address: "Malaz, Riyadh",
    google_maps_uri: "https://maps.google.com/?cid=2",
    website_url: null,
    report_url: "https://support.google.com",
    detected_value: {},
    expected_value: {},
    severity: "high",
    confidence: null,
    source: "manual",
    source_keyword: null,
    first_seen_at: "2026-12-26T10:00:00Z",
    last_seen_at: "2026-12-26T10:00:00Z",
    reported_at: null,
    resolved_at: "2026-12-26T12:00:00Z",
    notes: null,
    case_id: "CASE-1",
    outcome: "resolved",
  },
];

function renderAlerts() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <GuardAlertsCases />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  state.locale = "en";
  api.apiFetch.mockReset();
  api.apiFetch.mockImplementation(async (url: string, init?: RequestInit) => {
    if (url.startsWith("/api/v1/guard/alerts?") && !init?.method) {
      return { items: ALERTS, total: ALERTS.length };
    }
    if (url === "/api/v1/guard/alerts/bulk-status" && init?.method === "POST") {
      return { updated: 1, skipped: 0 };
    }
    if (url === "/api/v1/guard/alerts/bulk-whitelist" && init?.method === "POST") {
      return { updated: 1, skipped: 0 };
    }
    throw new Error(`unexpected apiFetch ${init?.method ?? "GET"} ${url}`);
  });
});

afterEach(() => {
  cleanup();
});

describe("GuardAlertsCases", () => {
  it("lists alerts with type, listing, status and links to detail and report guide", async () => {
    renderAlerts();

    expect(await screen.findByText("Sayvors Fake Branch")).toBeInTheDocument();
    const table = screen.getByRole("table");
    expect(within(table).getByText("Fake listing")).toBeInTheDocument();
    expect(within(table).getByText("Data tampered")).toBeInTheDocument();
    expect(screen.getByText("Open · 1")).toBeInTheDocument();
    expect(screen.getByText("CASE-1")).toBeInTheDocument();

    const detail = screen.getByRole("link", { name: /Sayvors Fake Branch/ });
    expect(detail).toHaveAttribute(
      "href",
      "/dashboard/protection?tab=alertsCases&alert=alert-fake",
    );
    expect(screen.getAllByRole("link", { name: "Report guide" })[0]).toHaveAttribute(
      "href",
      "/dashboard/protection?tab=alertsCases&alert=alert-fake&view=report-guide",
    );
  });

  it("bulk-marks selected open alerts as reported", async () => {
    const changed = vi.fn();
    window.addEventListener(GUARD_ALERTS_CHANGED_EVENT, changed);
    renderAlerts();
    await screen.findByText("Sayvors Fake Branch");

    fireEvent.click(screen.getByRole("checkbox", { name: "Select Sayvors Fake Branch" }));
    expect(screen.getByText("1 selected")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Mark reported" }));
    await waitFor(() =>
      expect(api.apiFetch).toHaveBeenCalledWith(
        "/api/v1/guard/alerts/bulk-status",
        expect.objectContaining({
          method: "POST",
          body: JSON.stringify({ alert_ids: ["alert-fake"], status: "REPORTED" }),
        }),
      ),
    );
    expect(await screen.findByText("1 alert(s) marked reported.")).toBeInTheDocument();
    expect(changed).toHaveBeenCalled();
    window.removeEventListener(GUARD_ALERTS_CHANGED_EVENT, changed);
    // Refetches the list after the mutation.
    expect(
      api.apiFetch.mock.calls.filter(([url]) =>
        String(url).startsWith("/api/v1/guard/alerts?"),
      ).length,
    ).toBeGreaterThanOrEqual(2);
  });

  it("whitelists only eligible selected alerts and disables the action otherwise", async () => {
    renderAlerts();
    await screen.findByText("Sayvors Fake Branch");

    fireEvent.click(
      screen.getByRole("checkbox", { name: "Select Sayvors Company Branch-Malaz" }),
    );
    const whitelist = screen.getByRole("button", { name: "Whitelist" });
    expect(whitelist).toBeDisabled();

    fireEvent.click(screen.getByRole("checkbox", { name: "Select Sayvors Fake Branch" }));
    expect(whitelist).toBeEnabled();
    fireEvent.click(whitelist);

    await waitFor(() =>
      expect(api.apiFetch).toHaveBeenCalledWith(
        "/api/v1/guard/alerts/bulk-whitelist",
        expect.objectContaining({
          method: "POST",
          body: JSON.stringify({ alert_ids: ["alert-fake"] }),
        }),
      ),
    );
    expect(await screen.findByText("1 item(s) added to the whitelist.")).toBeInTheDocument();
  });

  it("filters by status and type and paginates with selectable rows per page", async () => {
    api.apiFetch.mockImplementation(async (url: string, init?: RequestInit) => {
      if (url.startsWith("/api/v1/guard/alerts?") && !init?.method) {
        return {
          items: Array.from({ length: 12 }, (_, i) => ({
            ...ALERTS[0],
            id: `alert-${i + 1}`,
            alert_type: i === 11 ? "DATA_TAMPERED" : "FAKE_LISTING",
            status: i === 11 ? "RESOLVED" : "OPEN",
            listing_name: `Branch ${i + 1}`,
          })),
          total: 12,
        };
      }
      return {};
    });
    renderAlerts();
    await screen.findByText("Branch 1");

    expect(screen.getByTestId("table-pagination-summary")).toHaveTextContent(
      "Showing 1–10 of 12",
    );
    expect(screen.getAllByRole("row")).toHaveLength(11); // header + 10 rows
    expect(screen.getByText("Open · 11")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(screen.getByTestId("table-pagination-summary")).toHaveTextContent(
      "Showing 11–12 of 12",
    );
    expect(screen.getByText("Branch 12")).toBeInTheDocument();
    expect(screen.queryByText("Branch 1")).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Rows per page"), {
      target: { value: "20" },
    });
    expect(screen.getByTestId("table-pagination-summary")).toHaveTextContent(
      "Showing 1–12 of 12",
    );
    expect(screen.getAllByRole("row")).toHaveLength(13);

    // Status filter.
    fireEvent.change(screen.getByLabelText("Status"), {
      target: { value: "RESOLVED" },
    });
    expect(screen.getByTestId("table-pagination-summary")).toHaveTextContent(
      "Showing 1–1 of 1",
    );
    expect(screen.getByText("Branch 12")).toBeInTheDocument();
    expect(screen.queryByText("Branch 1")).not.toBeInTheDocument();

    // Type filter in combination can yield no matches with a clear action.
    fireEvent.change(screen.getByLabelText("Type"), {
      target: { value: "FAKE_LISTING" },
    });
    expect(screen.getByText("No alerts match these filters.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    expect(screen.getByTestId("table-pagination-summary")).toHaveTextContent(
      "Showing 1–12 of 12",
    );
  });

  it("renders Arabic type and status labels", async () => {
    state.locale = "ar";
    renderAlerts();
    const table = await screen.findByRole("table");
    expect(within(table).getByText("قائمة مزيفة")).toBeInTheDocument();
    expect(within(table).getByText("مفتوح")).toBeInTheDocument();
    expect(within(table).getByText("مُغلق")).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: "تحديد الكل" })).toBeInTheDocument();
  });
});
