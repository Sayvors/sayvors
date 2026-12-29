import type { ComponentProps } from "react";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({ apiFetch: vi.fn() }));
const queries = vi.hoisted(() => ({
  invalidateQueries: vi.fn(),
  useQuery: vi.fn(),
}));

vi.mock("next/link", () => ({
  default: ({ href, children, ...props }: ComponentProps<"a">) => (
    <a href={String(href)} {...props}>
      {children}
    </a>
  ),
}));

vi.mock("@tanstack/react-query", () => ({
  useQuery: queries.useQuery,
  useQueryClient: () => ({ invalidateQueries: queries.invalidateQueries }),
}));

vi.mock("@/lib/api-rag", () => api);
vi.mock("@/lib/i18n/I18nProvider", () => ({
  useI18n: () => ({ locale: "en", dir: "ltr" }),
}));

import GuardPage from "./page";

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
  performance: {
    available: true,
    window_days: 7,
    totals: {
      impressions_maps: 120,
      website_clicks: 7,
      calls: 4,
      directions: 3,
    },
  },
  has_snapshot: true,
};

const MODE_ON = {
  enabled: true,
  monitored_locations: 1,
  total_locations: 1,
  all_locations_enabled: true,
};

const RESTORABLE = {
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

const HISTORY_ONLY = {
  ...RESTORABLE,
  id: "chg-2",
  field: "place_id",
  label: "Place ID",
  old_value: "ChIJ-old",
  new_value: "ChIJ-new",
  restorable: false,
};

const COMPETITOR_CHANGE = {
  id: "comp-chg-1",
  place_id: "place-rival",
  competitor_name: "Rival Coffee",
  field: "rating",
  label: "Rating",
  old_value: 4.2,
  new_value: 4.4,
  source: "google_places",
  detected_at: "2026-12-19T07:00:00Z",
};

function mockQueries() {
  queries.useQuery.mockImplementation(
    (options: { queryKey: readonly unknown[] }) => {
      const key = options.queryKey;
      if (key[0] === "billing" && key[1] === "entitlements") {
        return {
          data: {
            plan_slug: "enterprise",
            features: { guard: true, brand_protection: true },
          },
          isPending: false,
          isError: false,
          isFetching: false,
          refetch: vi.fn(),
        };
      }
      if (key[0] === "guard" && key[1] === "locations") {
        return {
          data: { items: [LOCATION], total: 1, mode: MODE_ON },
          isPending: false,
          isError: false,
          isFetching: false,
          refetch: vi.fn(),
        };
      }
      if (key[0] === "guard" && key[1] === "changes") {
        return {
          data: { items: [RESTORABLE, HISTORY_ONLY], total: 2 },
          isPending: false,
          isError: false,
          isFetching: false,
          refetch: vi.fn(),
        };
      }
      if (key[0] === "guard" && key[1] === "competitor-changes") {
        return {
          data: { items: [COMPETITOR_CHANGE], total: 1 },
          isPending: false,
          isError: false,
          isFetching: false,
          refetch: vi.fn(),
        };
      }
      if (key[0] === "guard" && key[1] === "performance") {
        return {
          data: {
            items: [
              {
                date: "2026-12-17",
                impressions_maps: 12,
                impressions_search: 4,
                calls: 1,
                website_clicks: 2,
                directions: 3,
              },
              {
                date: "2026-12-18",
                impressions_maps: 18,
                impressions_search: 5,
                calls: 2,
                website_clicks: 3,
                directions: 4,
              },
            ],
            days: 30,
            totals: {
              impressions_maps: 30,
              impressions_search: 9,
              calls: 3,
              website_clicks: 5,
              directions: 7,
            },
            has_data: true,
          },
          isPending: false,
          isError: false,
          isFetching: false,
          refetch: vi.fn(),
        };
      }
      if (key[0] === "guard" && key[1] === "brand") {
        return {
          data: {
            brand: {
              id: "brand-1",
              name: "Riyadh Branch",
              region_code: "SA",
              center_lat: null,
              center_lng: null,
              radius_meters: 15000,
              official_domains: ["riyadh.example"],
              alert_email: "owner@example.com",
              scan_enabled: true,
              scan_interval_hours: 12,
              last_scan_at: null,
              next_scan_at: null,
              last_scan_error: null,
              consecutive_failures: 0,
              places_configured: true,
            },
            keywords: [],
            whitelist: [],
            scans: [],
            alerts_summary: { total: 0, open: 0, open_fake: 0, open_tampered: 0 },
          },
          isPending: false,
          isError: false,
          isFetching: false,
          refetch: vi.fn(),
        };
      }
      if (key[0] === "guard" && key[1] === "brand-alerts") {
        return {
          data: { items: [], total: 0, limit: 100, offset: 0 },
          isPending: false,
          isError: false,
          isFetching: false,
          refetch: vi.fn(),
        };
      }
      throw new Error(`unexpected query ${JSON.stringify(key)}`);
    },
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  mockQueries();
  window.history.replaceState({}, "", "/dashboard/guard?channel=ch-1");
  api.apiFetch.mockImplementation(async (path: string, init?: RequestInit) => {
    if (path.startsWith("/api/v1/guard/locations?") && !init?.method) {
      return { items: [LOCATION], total: 1, mode: MODE_ON };
    }
    if (path === "/api/v1/guard/mode" && init?.method === "PATCH") {
      return { ...MODE_ON, enabled: false, monitored_locations: 0, all_locations_enabled: false };
    }
    if (path.startsWith("/api/v1/guard/changes?")) {
      return { items: [RESTORABLE, HISTORY_ONLY], total: 2 };
    }
    if (path.startsWith("/api/v1/guard/competitor-changes?")) {
      return { items: [COMPETITOR_CHANGE], total: 1 };
    }
    if (path === "/api/v1/guard/competitors/refresh" && init?.method === "POST") {
      return { configured: true, inserted: 3, changes: 2, reason: null };
    }
    if (path === "/api/v1/guard/locations/ch-1/check" && init?.method === "POST") {
      return { changed: 2 };
    }
    if (path === "/api/v1/guard/restore" && init?.method === "POST") {
      return {
        request_id: "req-1",
        status: "pending",
        kind: "guard_restore",
        kind_label: "Restore Google profile",
        created: true,
        title: "Restore 1 Google profile field",
        approvals_url: "/dashboard/approvals/req-1",
      };
    }
    throw new Error(`unexpected apiFetch ${init?.method ?? "GET"} ${path}`);
  });
});

afterEach(() => {
  cleanup();
});

describe("Guard dashboard page", () => {
  it("documents the best use case and what Guard can restore for owners", async () => {
    render(<GuardPage />);

    expect(
      await screen.findByRole("heading", {
        name: "When a Google profile edit isn't yours, Guard catches it and helps you undo it",
      }),
    ).toBeInTheDocument();
    expect(screen.getByText("Unauthorized or accidental edit")).toBeInTheDocument();
    expect(screen.getByText("Silent change from Google's side")).toBeInTheDocument();
    expect(screen.getByText("Best use case in practice")).toBeInTheDocument();
    expect(screen.getByText("Restore through approval")).toBeInTheDocument();
    expect(
      screen.getByText("Change history is kept for 365 days; the current snapshot is never pruned."),
    ).toBeInTheDocument();
  });

  it("renders the stored daily performance trend for the selected location", async () => {
    render(<GuardPage />);
    expect(await screen.findByText("Performance trend")).toBeInTheDocument();
    expect(screen.getByText(/Map views: 30/)).toBeInTheDocument();
    expect(
      screen.getByRole("img", { name: /Performance trend: Map views/ }),
    ).toBeInTheDocument();
  });

  it("shows detected competitor changes and refreshes them on demand", async () => {
    render(<GuardPage />);
    expect(await screen.findByText("Competitor changes")).toBeInTheDocument();
    expect(screen.getByText("Rival Coffee")).toBeInTheDocument();
    expect(screen.getByText("Rating")).toBeInTheDocument();
    expect(screen.getByText("4.2")).toBeInTheDocument();
    expect(screen.getByText("4.4")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Refresh competitors" }));

    await waitFor(() =>
      expect(api.apiFetch).toHaveBeenCalledWith(
        "/api/v1/guard/competitors/refresh",
        expect.objectContaining({ method: "POST" }),
      ),
    );
    expect(
      await screen.findByText(
        "Refreshed competitors: 3 peer(s) saved, 2 change(s) detected.",
      ),
    ).toBeInTheDocument();
  });

  it("toggles workspace Guard mode and explains what on/off do", async () => {
    render(<GuardPage />);
    expect(await screen.findByText("Guard is on. Your profiles are protected.")).toBeInTheDocument();
    const toggle = screen.getByRole("switch", { name: "Guard mode" });
    expect(toggle).toHaveAttribute("aria-checked", "true");

    fireEvent.click(toggle);

    await waitFor(() =>
      expect(api.apiFetch).toHaveBeenCalledWith(
        "/api/v1/guard/mode",
        expect.objectContaining({
          method: "PATCH",
          body: JSON.stringify({ enabled: false }),
        }),
      ),
    );
    expect(
      await screen.findByText(
        "Guard mode turned off. Scheduled checks are paused; history is kept.",
      ),
    ).toBeInTheDocument();
  });

  it("checks a location on demand and reports the changed field count", async () => {
    render(<GuardPage />);
    expect(await screen.findByText("Riyadh Branch")).toBeInTheDocument();
    expect(screen.getByText(/120/)).toBeInTheDocument();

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
  });

  it("requests restore only for selected restorable changes and links to approvals", async () => {
    render(<GuardPage />);
    await screen.findByText("Riyadh Branch");
    expect(screen.getAllByText("Detected by: Scheduled check")).toHaveLength(2);
    expect(screen.getByText("Old description")).toBeInTheDocument();
    expect(screen.getByText("Unauthorized description")).toBeInTheDocument();

    const restoreButton = screen.getByRole("button", {
      name: "Request restore (0)",
    });
    expect(restoreButton).toBeDisabled();
    expect(
      screen.getByRole("checkbox", { name: /Select Place ID/ }),
    ).toBeDisabled();

    fireEvent.click(
      screen.getByRole("checkbox", { name: /Select Description/ }),
    );
    fireEvent.click(
      screen.getByRole("button", { name: "Request restore (1)" }),
    );

    await waitFor(() => {
      const call = api.apiFetch.mock.calls.find(
        ([path, init]) =>
          path === "/api/v1/guard/restore" && init?.method === "POST",
      );
      expect(call).toBeTruthy();
      expect(JSON.parse(String(call?.[1]?.body))).toEqual({
        change_ids: ["chg-1"],
      });
    });
    expect(
      await screen.findByText(
        "Restore request created. Approve it in Approvals before Google is changed.",
      ),
    ).toBeInTheDocument();
    const link = screen.getByRole("link", { name: /Open Approvals/ });
    expect(link).toHaveAttribute("href", "/dashboard/approvals/req-1");
  });

  it("separates monitoring and brand protection into tabs", async () => {
    render(<GuardPage />);

    const monitoringTab = await screen.findByRole("tab", {
      name: "Monitoring & edits",
    });
    expect(monitoringTab).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText("Guard is on. Your profiles are protected.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "Brand protection" }));

    expect(
      await screen.findByText("How brand protection works"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Official branches under your brand"),
    ).toBeInTheDocument();
    expect(screen.queryByText("Guard is on. Your profiles are protected.")).not.toBeInTheDocument();
    expect(window.location.hash).toBe("#brand-protection");

    fireEvent.click(screen.getByRole("tab", { name: "Monitoring & edits" }));
    expect(await screen.findByText("Guard is on. Your profiles are protected.")).toBeInTheDocument();
    expect(window.location.hash).toBe("");
  });

  it("opens the brand protection tab from the #brand-protection link", async () => {
    window.history.replaceState({}, "", "/dashboard/guard#brand-protection");
    render(<GuardPage />);

    expect(
      await screen.findByRole("tab", { name: "Brand protection" }),
    ).toHaveAttribute("aria-selected", "true");
    expect(
      await screen.findByText("How brand protection works"),
    ).toBeInTheDocument();
  });

  it("links to per-location pages and surfaces open changes on other locations", async () => {
    const second = {
      ...LOCATION,
      channel_id: "ch-2",
      location_id: "loc-2",
      name: "Makkah Branch",
      open_changes: 1,
      change_count: 1,
    };
    queries.useQuery.mockImplementation(
      (options: { queryKey: readonly unknown[] }) => {
        const key = options.queryKey;
        if (key[0] === "billing" && key[1] === "entitlements") {
          return {
            data: {
              plan_slug: "enterprise",
              features: { guard: true, brand_protection: true },
            },
            isPending: false,
            isError: false,
            isFetching: false,
            refetch: vi.fn(),
          };
        }
        if (key[0] === "guard" && key[1] === "locations") {
          return {
            data: {
              items: [{ ...LOCATION, open_changes: 0 }, second],
              total: 2,
              mode: { ...MODE_ON, monitored_locations: 2, total_locations: 2 },
            },
            isPending: false,
            isError: false,
            isFetching: false,
            refetch: vi.fn(),
          };
        }
        if (key[0] === "guard" && key[1] === "changes") {
          const channel = key[2];
          return {
            data:
              channel === "ch-2"
                ? { items: [RESTORABLE], total: 1 }
                : { items: [], total: 0 },
            isPending: false,
            isError: false,
            isFetching: false,
            refetch: vi.fn(),
          };
        }
        if (key[0] === "guard" && key[1] === "competitor-changes") {
          return {
            data: { items: [], total: 0 },
            isPending: false,
            isError: false,
            isFetching: false,
            refetch: vi.fn(),
          };
        }
        if (key[0] === "guard" && key[1] === "performance") {
          return {
            data: { items: [], has_data: false, totals: {} },
            isPending: false,
            isError: false,
            isFetching: false,
            refetch: vi.fn(),
          };
        }
        if (key[0] === "guard" && key[1] === "brand") {
          return {
            data: {
              brand: {
                id: "brand-1",
                name: "Riyadh Branch",
                region_code: "SA",
                center_lat: null,
                center_lng: null,
                radius_meters: 15000,
                official_domains: [],
                alert_email: null,
                scan_enabled: false,
                scan_interval_hours: 12,
                last_scan_at: null,
                next_scan_at: null,
                last_scan_error: null,
                consecutive_failures: 0,
                places_configured: false,
              },
              keywords: [],
              whitelist: [],
              scans: [],
              alerts_summary: { total: 0, open: 0, open_fake: 0, open_tampered: 0 },
            },
            isPending: false,
            isError: false,
            isFetching: false,
            refetch: vi.fn(),
          };
        }
        if (key[0] === "guard" && key[1] === "brand-alerts") {
          return {
            data: { items: [], total: 0, limit: 100, offset: 0 },
            isPending: false,
            isError: false,
            isFetching: false,
            refetch: vi.fn(),
          };
        }
        throw new Error(`unexpected query ${JSON.stringify(key)}`);
      },
    );
    render(<GuardPage />);

    expect(
      await screen.findByRole("link", { name: "Open the Guard page for Riyadh Branch" }),
    ).toHaveAttribute("href", "/dashboard/guard/locations/ch-1");
    expect(
      await screen.findByText("Open changes on other locations"),
    ).toBeInTheDocument();

    fireEvent.click(
      screen.getByRole("button", { name: "Makkah Branch1 open" }),
    );

    expect(await screen.findByText("Description")).toBeInTheDocument();
    expect(screen.getByText(/Viewing: Makkah Branch/)).toBeInTheDocument();
  });

  it("toggles monitoring and acknowledges a change", async () => {
    api.apiFetch.mockImplementation(async (path: string, init?: RequestInit) => {
      if (path.startsWith("/api/v1/guard/locations?") && !init?.method) {
        return { items: [LOCATION], total: 1, mode: MODE_ON };
      }
      if (path.startsWith("/api/v1/guard/changes?")) {
        return { items: [RESTORABLE, HISTORY_ONLY], total: 2 };
      }
      if (path.startsWith("/api/v1/guard/competitor-changes?")) {
        return { items: [COMPETITOR_CHANGE], total: 1 };
      }
      if (path === "/api/v1/guard/locations/ch-1" && init?.method === "PATCH") {
        return LOCATION;
      }
      if (path === "/api/v1/guard/changes/acknowledge" && init?.method === "POST") {
        return { acknowledged: 1 };
      }
      throw new Error(`unexpected apiFetch ${init?.method ?? "GET"} ${path}`);
    });

    render(<GuardPage />);
    await screen.findByText("Riyadh Branch");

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

    fireEvent.click(
      screen.getAllByRole("button", { name: "Acknowledge" })[0],
    );
    await waitFor(() =>
      expect(api.apiFetch).toHaveBeenCalledWith(
        "/api/v1/guard/changes/acknowledge",
        expect.objectContaining({
          method: "POST",
          body: JSON.stringify({ change_ids: ["chg-1"] }),
        }),
      ),
    );
  });

  it("keeps the embedded view in sync when the shell switches tabs", async () => {
    const { rerender } = render(<GuardPage embedded initialTab="brand" />);
    expect(
      await screen.findByText(
        "Brand protection — fake listings, websites & unauthorized edits",
      ),
    ).toBeInTheDocument();

    // Switching Protection → Scanning & monitoring to Branch changes must
    // remount/reset to the change-history view, not keep the brand panel.
    rerender(<GuardPage embedded changesOnly initialTab="monitoring" />);
    await waitFor(() =>
      expect(
        screen.queryByText(
          "Brand protection — fake listings, websites & unauthorized edits",
        ),
      ).not.toBeInTheDocument(),
    );
    expect(await screen.findByText(/Change history/)).toBeInTheDocument();
    expect(screen.queryByText("Monitored locations")).not.toBeInTheDocument();
    expect(screen.queryByText("BEST USE CASE")).not.toBeInTheDocument();
  });

  it("renders only documentation in the Info view", async () => {
    render(<GuardPage embedded docsOnly initialTab="brand" />);
    expect(await screen.findByText("BEST USE CASE")).toBeInTheDocument();
    expect(
      screen.queryByText(
        "Brand protection — fake listings, websites & unauthorized edits",
      ),
    ).not.toBeInTheDocument();
    expect(screen.queryByText("Monitored locations")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Refresh" })).not.toBeInTheDocument();
  });
});
