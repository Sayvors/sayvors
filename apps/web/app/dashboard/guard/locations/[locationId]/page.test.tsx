import type { ComponentProps } from "react";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({ apiFetch: vi.fn() }));
const queries = vi.hoisted(() => ({ useQuery: vi.fn() }));

vi.mock("next/link", () => ({
  default: ({ href, children, ...props }: ComponentProps<"a">) => (
    <a href={String(href)} {...props}>
      {children}
    </a>
  ),
}));
vi.mock("next/navigation", () => ({
  useParams: () => ({ locationId: "ch-1" }),
}));
vi.mock("@tanstack/react-query", () => ({
  useQuery: queries.useQuery,
  useQueryClient: () => ({ invalidateQueries: vi.fn() }),
}));
vi.mock("@/lib/api-rag", () => api);
vi.mock("@/lib/i18n/I18nProvider", () => ({
  useI18n: () => ({ locale: "en", dir: "ltr" }),
}));

import GuardLocationPage from "./page";

const LOCATION = {
  channel_id: "ch-1",
  location_id: "loc-1",
  name: "Riyadh Branch",
  status: "active",
  monitor_enabled: true,
  last_checked_at: "2026-12-19T08:00:00Z",
  next_check_at: "2026-12-19T20:00:00Z",
  last_changed_at: "2026-12-19T07:30:00Z",
  last_error: null,
  consecutive_failures: 0,
  change_count: 2,
  open_changes: 1,
  has_snapshot: true,
  fields: {
    title: "Riyadh Branch",
    description: "Branch description rendered as readable text.",
    phone_primary: "+966500000001",
    website: "https://riyadh.example",
    attributes: '{"url_instagram":"https://instagram.com/riyadh"}',
    regular_hours:
      '{"Monday":{"open":"00:00","close":"24:00","closed":false,"all_day":true},"Friday":{"open":"","close":"","closed":true,"all_day":false}}',
    place_id: "loc-1",
  },
};

const CHANGE = {
  id: "chg-1",
  channel_id: "ch-1",
  location_id: "loc-1",
  field: "description",
  label: "Description",
  old_value: "Old description",
  new_value: "Unauthorized description",
  source: "scheduled",
  detected_at: "2026-12-19T07:30:00Z",
  acknowledged_at: null,
  restored_at: null,
  restore_request_id: null,
  restorable: true,
};

const ALERT = {
  id: "alert-1",
  alert_type: "DATA_TAMPERED",
  status: "OPEN",
  place_id: "loc-1",
  channel_id: "ch-1",
  listing_name: "Riyadh Branch",
  address: "Riyadh",
  severity: "high",
  first_seen_at: "2026-12-19T07:30:00Z",
  last_seen_at: "2026-12-19T07:30:00Z",
  detected_value: {
    changes: [
      {
        field: "description",
        label: "Description",
        old: "Old description",
        new: "Unauthorized description",
      },
    ],
  },
  expected_value: {},
};

function mockQueries() {
  queries.useQuery.mockImplementation((options: { queryKey: readonly unknown[] }) => {
    const key = options.queryKey;
    if (key[0] === "guard" && key[1] === "location") {
      return { data: LOCATION, isLoading: false, isError: false, isFetching: false, refetch: vi.fn() };
    }
    if (key[0] === "guard" && key[1] === "location-changes") {
      return {
        data: { items: [CHANGE], total: 1 },
        isLoading: false,
        isError: false,
        refetch: vi.fn(),
      };
    }
    if (key[0] === "guard" && key[1] === "location-alerts") {
      return {
        data: { items: [ALERT], total: 1 },
        isLoading: false,
        isError: false,
        refetch: vi.fn(),
      };
    }
    if (key[0] === "guard" && key[1] === "brand") {
      return {
        data: {
          whitelist: [
            {
              id: "wl-1",
              channel_id: "ch-1",
              place_id: "loc-1",
              source: "google_channel",
              validation_status: "valid",
              is_active: true,
            },
          ],
        },
        isLoading: false,
        isError: false,
      };
    }
    if (key[0] === "guard" && key[1] === "location-performance") {
      return {
        data: {
          items: [
            {
              date: "2026-12-18",
              impressions_maps: 20,
              impressions_search: 5,
              calls: 2,
              website_clicks: 1,
              directions: 3,
            },
          ],
          has_data: true,
          totals: {
            impressions_maps: 20,
            impressions_search: 5,
            calls: 2,
            website_clicks: 1,
            directions: 3,
          },
        },
        isLoading: false,
        isError: false,
      };
    }
    throw new Error(`unexpected query ${JSON.stringify(key)}`);
  });
}

afterEach(() => {
  cleanup();
});

describe("Guard location page", () => {
  it("shows the branch snapshot, change history, alerts and profile links", async () => {
    mockQueries();
    api.apiFetch.mockResolvedValue({});
    render(<GuardLocationPage />);

    expect(screen.getByRole("heading", { name: "Riyadh Branch" })).toBeInTheDocument();
    expect(screen.getByText("Official branch · Verified on Google")).toBeInTheDocument();
    expect(screen.getByText("Current profile snapshot")).toBeInTheDocument();
    expect(screen.getByText("+966500000001")).toBeInTheDocument();
    expect(screen.getByText("Overview")).toBeInTheDocument();
    expect(screen.getByText("Contact & location")).toBeInTheDocument();
    expect(screen.getByText("Hours")).toBeInTheDocument();
    expect(screen.getByText("Services & attributes")).toBeInTheDocument();
    expect(screen.getByText("Google details")).toBeInTheDocument();
    expect(screen.getByText("Branch description rendered as readable text.")).toBeInTheDocument();
    expect(screen.getAllByText("Open 24 hours").length).toBeGreaterThan(0);
    expect(screen.getByRole("link", { name: "Instagram ↗" })).toHaveAttribute(
      "href",
      "https://instagram.com/riyadh",
    );
    expect(screen.queryByText(/"closed":true/)).not.toBeInTheDocument();
    expect(screen.getByText("Change history")).toBeInTheDocument();
    expect(screen.getByText("Detected by: Scheduled check")).toBeInTheDocument();
    expect(screen.getAllByText("Unauthorized description").length).toBeGreaterThan(0);
    expect(screen.getByText("Unauthorized edit")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Open report guide →" }),
    ).toHaveAttribute("href", "/dashboard/guard/alerts/alert-1/report-guide");
    expect(
      screen.getByRole("link", { name: "← Back to Guard" }),
    ).toHaveAttribute("href", "/dashboard/guard");
    expect(
      screen.getAllByRole("link", { name: "Open Brand protection →" })[0],
    ).toHaveAttribute("href", "/dashboard/guard#brand-protection");
  });

  it("requests restore only for selected changes", async () => {
    mockQueries();
    api.apiFetch.mockResolvedValue({
      request_id: "req-1",
      approvals_url: "/dashboard/approvals/req-1",
    });
    render(<GuardLocationPage />);

    fireEvent.click(screen.getByRole("checkbox", { name: /Select Description/ }));
    fireEvent.click(screen.getByRole("button", { name: "Request restore (1)" }));

    await waitFor(() =>
      expect(api.apiFetch).toHaveBeenCalledWith(
        "/api/v1/guard/restore",
        expect.objectContaining({
          method: "POST",
          body: JSON.stringify({ change_ids: ["chg-1"] }),
        }),
      ),
    );
    expect(
      await screen.findByText(
        "Restore request created. Approve it in Approvals before Google is changed.",
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /Open Approvals/ }),
    ).toHaveAttribute("href", "/dashboard/approvals/req-1");
  });

  it("pauses monitoring and checks the location on demand", async () => {
    mockQueries();
    api.apiFetch.mockImplementation(async (path: string, init?: RequestInit) => {
      if (path === "/api/v1/guard/locations/ch-1/check" && init?.method === "POST") {
        return { changed: 2 };
      }
      if (path === "/api/v1/guard/locations/ch-1" && init?.method === "PATCH") {
        return { ...LOCATION, monitor_enabled: false };
      }
      throw new Error(`unexpected apiFetch ${path}`);
    });
    render(<GuardLocationPage />);

    fireEvent.click(screen.getByRole("button", { name: "Check now" }));
    await waitFor(() =>
      expect(api.apiFetch).toHaveBeenCalledWith(
        "/api/v1/guard/locations/ch-1/check",
        expect.objectContaining({ method: "POST" }),
      ),
    );
    expect(
      await screen.findByText("Check complete: 2 field(s) changed."),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Pause monitoring" }));
    await waitFor(() =>
      expect(api.apiFetch).toHaveBeenCalledWith(
        "/api/v1/guard/locations/ch-1",
        expect.objectContaining({
          method: "PATCH",
          body: JSON.stringify({ monitor_enabled: false }),
        }),
      ),
    );
  });
});
