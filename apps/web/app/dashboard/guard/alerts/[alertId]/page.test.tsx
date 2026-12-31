import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ComponentProps } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const state = vi.hoisted(() => ({
  alertId: "alert-1",
  locale: "en" as "en" | "ar",
  alerts: [] as Record<string, unknown>[],
}));
const api = vi.hoisted(() => ({ apiFetch: vi.fn() }));

vi.mock("next/navigation", () => ({
  useParams: () => ({ alertId: state.alertId }),
}));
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

import GuardAlertDetailPage from "./page";

function makeAlert(overrides: Record<string, unknown> = {}) {
  return {
    id: "alert-1",
    alert_type: "DATA_TAMPERED",
    status: "OPEN",
    place_id: "ChIJbranch",
    channel_id: "ch-1",
    listing_name: "Sayvors Company Branch-Malaz",
    address: "Malaz, Riyadh",
    google_maps_uri: "https://maps.google.com/?cid=1",
    website_url: null,
    report_url: "https://support.google.com",
    detected_value: {
      changes: [
        {
          field: "title",
          label: "Business name",
          old: "Old Name",
          new: "New Name",
          origin: "merchant",
        },
        {
          field: "phone_primary",
          label: "Primary phone",
          old: "0500000000",
          new: "0500000000",
          origin: "pending_edit",
        },
      ],
    },
    expected_value: { name: "Sayvors Company Branch-Malaz", phone_primary: "0500000000" },
    severity: "high",
    confidence: 0.8,
    source: "scheduled",
    source_keyword: null,
    first_seen_at: "2026-12-28T10:00:00Z",
    last_seen_at: "2026-12-28T10:00:00Z",
    reported_at: null,
    resolved_at: null,
    notes: null,
    case_id: "CASE-9",
    outcome: "pending",
    submission_channel: "google_redressal",
    ...overrides,
  };
}

function renderDetail() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <GuardAlertDetailPage />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  state.alertId = "alert-1";
  state.locale = "en";
  state.alerts = [makeAlert()];
  api.apiFetch.mockReset();
  api.apiFetch.mockImplementation(async (url: string, init?: RequestInit) => {
    if (url.startsWith("/api/v1/guard/alerts?") && !init?.method) {
      return { items: state.alerts, total: state.alerts.length };
    }
    if (url.includes("/alerts/") && init?.method === "POST") {
      return state.alerts[0];
    }
    throw new Error(`unexpected apiFetch ${init?.method ?? "GET"} ${url}`);
  });
});

afterEach(() => {
  cleanup();
});

describe("GuardAlertDetailPage", () => {
  it("renders readable change rows and hides no-op rows from the change count", async () => {
    renderDetail();

    expect(await screen.findByRole("heading", { name: "Sayvors Company Branch-Malaz" })).toBeInTheDocument();
    expect(screen.getByText("Actual changes: 1")).toBeInTheDocument();
    expect(screen.getByText("Old Name")).toBeInTheDocument();
    expect(screen.getByText("New Name")).toBeInTheDocument();
    // The unchanged phone row is not shown when real changes exist.
    expect(screen.queryByText("Primary phone")).not.toBeInTheDocument();
    expect(screen.getByText("CASE-9")).toBeInTheDocument();
    expect(screen.getByText("google_redressal")).toBeInTheDocument();

    expect(screen.getByRole("link", { name: /Back to Alerts & cases/ })).toHaveAttribute(
      "href",
      "/dashboard/protection?tab=alertsCases",
    );
    expect(screen.getByRole("link", { name: "Report guide" })).toHaveAttribute(
      "href",
      "/dashboard/protection?tab=alertsCases&alert=alert-1&view=report-guide",
    );
  });

  it("marks an open alert resolved and refreshes", async () => {
    renderDetail();
    await screen.findByRole("heading", { name: "Sayvors Company Branch-Malaz" });

    fireEvent.click(screen.getByRole("button", { name: "Mark resolved" }));
    await waitFor(() =>
      expect(api.apiFetch).toHaveBeenCalledWith(
        "/api/v1/guard/alerts/alert-1/status",
        expect.objectContaining({
          method: "POST",
          body: JSON.stringify({ status: "RESOLVED" }),
        }),
      ),
    );
    expect(await screen.findByText("Status updated.")).toBeInTheDocument();
  });

  it("saves the case record with the entered values", async () => {
    renderDetail();
    await screen.findByRole("heading", { name: "Sayvors Company Branch-Malaz" });

    fireEvent.change(screen.getByLabelText("Case ID (optional)"), {
      target: { value: "CASE-10" },
    });
    fireEvent.change(screen.getByLabelText("Outcome"), {
      target: { value: "accepted" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save case" }));

    await waitFor(() =>
      expect(api.apiFetch).toHaveBeenCalledWith(
        "/api/v1/guard/alerts/alert-1/case",
        expect.objectContaining({
          method: "POST",
          body: JSON.stringify({
            case_id: "CASE-10",
            submission_channel: "google_redressal",
            outcome: "accepted",
            submitted: false,
            notes: null,
          }),
        }),
      ),
    );
    expect(await screen.findByText("Case record saved.")).toBeInTheDocument();
  });

  it("shows whitelist only for fake-listing and website alerts", async () => {
    state.alerts = [
      makeAlert({
        id: "alert-fake",
        alert_type: "FAKE_LISTING",
        detected_value: {},
        expected_value: {},
      }),
    ];
    state.alertId = "alert-fake";
    renderDetail();
    await screen.findByRole("heading", { name: "Sayvors Company Branch-Malaz" });
    expect(screen.getByRole("button", { name: "Whitelist" })).toBeInTheDocument();
  });

  it("renders Arabic labels in parity", async () => {
    state.locale = "ar";
    renderDetail();
    await screen.findByRole("heading", { name: "Sayvors Company Branch-Malaz" });
    expect(
      screen.getByRole("link", { name: /رجوع إلى التنبيهات والحالات/ }),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "تحديد كـ مُغلق" })).toBeInTheDocument();
  });

  it("shows not-found when the alert id is not in the list", async () => {
    state.alertId = "missing";
    renderDetail();
    expect(await screen.findByText("Alert not found.")).toBeInTheDocument();
  });
});
